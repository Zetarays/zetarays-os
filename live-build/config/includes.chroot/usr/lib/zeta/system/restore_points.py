# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: automatic restore points before system updates (5.0).

A restore point is a Timeshift snapshot of the system files (rsync mode, the
installed system is ext4; system/snapshots.py and /usr/libexec/zeta-snapshot
take it). Every apt run that installs or removes packages (Software Update,
the Software page, unattended security updates, apt in a terminal) first
calls /usr/libexec/zeta-restore-point through the APT hook
/etc/apt/apt.conf.d/80zeta-restore-point (DPkg::Pre-Invoke). That helper asks
decide() below whether a restore point is due:

  - the switch in Settings > Backup is on (/etc/zeta/restore-points.conf,
    on when the file is missing);
  - the installed system, not the live one, not a chroot (the image build
    and the installer run apt in a chroot), and Timeshift is there;
  - the newest restore point, or the last attempt, is at least 6 hours old;
  - disk space: the FIRST restore point is a copy of the whole system, so
    it needs free bytes >= 1.2 x the estimated size of that copy
    (first_size()); later ones copy only what changed and need 10% of the
    disk free and at least 5 GB;
  - on battery, the charge is at least 30%.

The size of the first copy is estimated without scanning the disk at every
apt run: the smaller of (a) the used bytes of the system filesystem
(statvfs, an upper bound: it also counts /home when /home is on the same
partition, as the installer makes it) and (b) the installed size of the
Debian packages (dpkg's status file, read in a few milliseconds) plus the
few big trees no package owns (/opt, /usr/local, Ollama's models, Flatpak,
Snap), measured with `du` by the root helper only when a first copy is
being considered, at most once a day, and kept in the state file.
Timeshift's own estimate ("snapshot_size" in timeshift.json) is written by
Timeshift only after its first snapshot, so it cannot help here.

Only the newest five automatic restore points are kept (the ones the user
made in Settings stay). The helper never makes apt fail: whatever happens,
the hook goes on, and the snapshot is the only wait.

Going back (6.0): Settings > Backup restores a restore point with one click
and a confirmation (pkexec /usr/libexec/zeta-snapshot-restore NAME, then
the computer restarts), and the repair tool of the live USB restores one
onto an installed system that no longer starts (restore_onto()). Both build
Timeshift's command with restore_command() and first add the protected
folders to the restore point's own exclusion list (protect_snapshot()), so
a restore never writes over them.

Everything else here is pure or reads files anyone can read, so Settings,
the voice commands and the tests use the same rules as the root helper.
"""
import datetime
import glob
import json
import os
import re
import subprocess

from system import load_json, save_json

CONF = "/etc/zeta/restore-points.conf"
STATE = "/var/lib/zeta/restore-point.json"
HELPER = "/usr/libexec/zeta-restore-point"
HOOK = "/etc/apt/apt.conf.d/80zeta-restore-point"
POWER_SUPPLY = "/sys/class/power_supply"
INTERVAL = 6 * 3600          # at most one automatic restore point every 6 hours
KEEP = 5                     # automatic restore points kept
MIN_FREE = 0.10              # later ones: skipped below 10% free on the system disk
GB = 1024 ** 3
MIN_FREE_BYTES = 5 * GB      # later ones: and below 5 GB free
FIRST_MARGIN = 1.2           # the first one: free >= 1.2 x the estimated copy
MIN_BATTERY = 30             # skipped on battery below 30%
DPKG_STATUS = "/var/lib/dpkg/status"
# big trees no package owns, copied by Timeshift (sized by the root helper)
EXTRA_TREES = ("/opt", "/usr/local", "/usr/share/ollama", "/var/lib/ollama", "/var/lib/flatpak",
               "/var/lib/snapd")
EXTRA_MAX_AGE = 24 * 3600
TIMESHIFT = "/usr/bin/timeshift"
SNAPSHOTS = "timeshift/snapshots"        # under the root of the system (rsync mode)
NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")
DEVICE_RE = re.compile(r"^(/dev/[A-Za-z0-9][A-Za-z0-9/_.:+-]*|UUID=[0-9A-Fa-f-]{4,64})$")
RESTORE_TIMEOUT = 3 * 3600
PROTECTED_LIST = "/etc/zeta/protected-paths"
# where shares and the user's own disks are mounted: never copied, never restored
ALWAYS_EXCLUDED = ("/srv", "/mnt", "/media", "/run/media")
EXCLUDE_LIST = "exclude.list"            # inside each restore point: what Timeshift skips

# why decide() said no (the helper logs it; Settings explains some of them)
OK, OFF, LIVE, CHROOT, NO_TIMESHIFT, RECENT, DISK, DISK_FIRST, DISK_UNKNOWN, BATTERY = (
    "ok", "off", "live", "chroot", "no-timeshift", "recent", "disk", "disk-first",
    "disk-unknown", "battery")


# ------------------------------------------------------------ configuration
def parse_conf(text):
    """{"enabled": bool, "origin": str} from the text of restore-points.conf.
    Unknown lines are ignored; a missing or unreadable value means on.
    origin "upgrade": written by the upgrade from 4.5 (tools/upgrade), which
    keeps it on only for who had «Snapshot before each system update» on;
    Settings says so until the user changes the switch."""
    conf = {"enabled": True, "origin": ""}
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" not in line:
            continue
        key, value = (x.strip().lower() for x in line.split("=", 1))
        if key == "enabled":
            if value in ("0", "no", "false", "off"):
                conf["enabled"] = False
            elif value in ("1", "yes", "true", "on"):
                conf["enabled"] = True
        elif key == "origin" and value in ("upgrade",):
            conf["origin"] = value
    return conf


def conf_text(enabled, origin=""):
    return ("# ZETA RAYS: automatic restore points before system updates\n"
            "# (Settings > Backup; written by /usr/libexec/zeta-snapshot)\n"
            "enabled=%d\n" % (1 if enabled else 0)) + ("origin=%s\n" % origin if origin else "")


def read_conf(path=None):
    try:
        with open(path or CONF, encoding="utf-8") as f:
            return parse_conf(f.read())
    except OSError:
        return parse_conf("")


def enabled(path=None):
    return read_conf(path)["enabled"]


def hook_installed():
    return os.path.exists(HOOK) and os.access(HELPER, os.X_OK)


# ------------------------------------------------------------ the decision
def decide(now, last, free_fraction, on_ac, battery, *, free_bytes=None, previous=False,
           first_size=None, is_enabled=True, live=False, chroot=False, timeshift=True):
    """(True, "ok") when an automatic restore point should be made now,
    otherwise (False, reason). Pure: every fact is an argument.

    now, last: epoch seconds (last None = never); free_fraction: 0..1;
    free_bytes: bytes free for the system; previous: a restore point already
    exists (only the changes are copied); first_size: the estimated size of
    the first copy (first_size()); on_ac: True, False or None (no battery, a
    desktop); battery: percent or None. A disk fact that could not be read
    is a reason to skip ("disk-unknown"), never to go ahead."""
    if not is_enabled:
        return False, OFF
    if live:
        return False, LIVE
    if chroot:
        return False, CHROOT
    if not timeshift:
        return False, NO_TIMESHIFT
    if last is not None and now - last < INTERVAL:
        return False, RECENT
    reason = disk_reason(free_fraction, free_bytes, previous, first_size)
    if reason:
        return False, reason
    if on_ac is False and battery is not None and battery < MIN_BATTERY:
        return False, BATTERY
    return True, OK


def power_state(root=None):
    """(on_ac, battery percent) from /sys/class/power_supply.

    on_ac: True when a charger is online, False when there is a battery and
    no charger online, None when there is no battery (a desktop computer:
    always "on AC"). percent: the average of the batteries' capacity, or None."""
    def read(path):
        try:
            with open(path, encoding="ascii", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return None
    mains_online = False
    capacities = []
    discharging = False
    for d in sorted(glob.glob(os.path.join(root or POWER_SUPPLY, "*"))):
        kind = read(os.path.join(d, "type"))
        if kind == "Battery":
            if read(os.path.join(d, "scope")) == "Device":
                continue                     # a mouse or headset battery
            cap = read(os.path.join(d, "capacity"))
            if cap is not None and cap.isdigit():
                capacities.append(int(cap))
            if read(os.path.join(d, "status")) == "Discharging":
                discharging = True
        elif kind in ("Mains", "USB", "USB_C", "USB_PD", "USB_PD_DRP", "Wireless"):
            if read(os.path.join(d, "online")) == "1":
                mains_online = True
    if not capacities:
        return None, None
    on_ac = mains_online or not discharging
    return on_ac, round(sum(capacities) / len(capacities))


def disk_reason(free_fraction, free_bytes, previous, first_size):
    """None when the disk has room, else the reason (pure)."""
    if free_bytes is None:
        return DISK_UNKNOWN
    if not previous:
        if not first_size:
            return DISK_UNKNOWN
        return None if free_bytes >= FIRST_MARGIN * first_size else DISK_FIRST
    if free_fraction is None:
        return DISK_UNKNOWN
    if free_fraction < MIN_FREE or free_bytes < MIN_FREE_BYTES:
        return DISK
    return None


def free_fraction(path="/"):
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    if not st.f_blocks:
        return None
    return st.f_bavail / st.f_blocks


def disk_facts(path="/"):
    """(free fraction, free bytes, used bytes) of the filesystem of `path`,
    Nones when it cannot be read. Free = what a non-root program may use
    (Timeshift's copy must leave the reserved blocks alone too)."""
    try:
        st = os.statvfs(path)
    except OSError:
        return None, None, None
    if not st.f_blocks:
        return None, None, None
    return (st.f_bavail / st.f_blocks, st.f_bavail * st.f_frsize,
            (st.f_blocks - st.f_bfree) * st.f_frsize)


def dpkg_bytes(status_text):
    """Installed size (bytes) of the packages dpkg's status file lists as
    installed. Pure."""
    total = 0
    for para in (status_text or "").split("\n\n"):
        installed, size = False, 0
        for line in para.splitlines():
            if line.startswith("Status:"):
                installed = line.split(":", 1)[1].split()[-1:] == ["installed"]
            elif line.startswith("Installed-Size:"):
                value = line.split(":", 1)[1].strip()
                size = int(value) if value.isdigit() else 0
        if installed:
            total += size * 1024
    return total


def first_size(used_bytes, packages_bytes, extra_bytes):
    """The estimated size of the first copy (pure): the smaller of the used
    bytes of the filesystem (an upper bound) and packages + extra trees;
    None when nothing is known."""
    parts = (packages_bytes or 0) + (extra_bytes or 0)
    if used_bytes and parts:
        return min(used_bytes, parts)
    return used_bytes or parts or None


def measure_extra(trees=EXTRA_TREES, protected=(), timeout=30):
    """Bytes of the big trees no package owns (root helper only: `du` on a
    few folders, one filesystem, never inside or above a protected path)."""
    total = 0
    for tree in trees:
        if not os.path.isdir(tree) or os.path.islink(tree):
            continue
        if any(under(tree, p) or under(p, tree) for p in protected):
            continue
        try:
            r = subprocess.run(["du", "-sxb", tree], capture_output=True, text=True, timeout=timeout,
                               env=dict(os.environ, LC_ALL="C.UTF-8"))
            total += int(r.stdout.split()[0])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            continue
    return total


def estimate_first(state, now, used_bytes, measure=False, protected=()):
    """first_size() for this computer. The extra trees come from the state
    file (measured by the root helper, at most once a day; `measure` lets
    the helper refresh it). Returns (size, state)."""
    try:
        with open(DPKG_STATUS, encoding="utf-8", errors="replace") as f:
            packages = dpkg_bytes(f.read())
    except OSError:
        packages = 0
    state = dict(state or {})
    extra = state.get("extra_bytes")
    fresh = isinstance(state.get("extra_time"), (int, float)) and now - state["extra_time"] < EXTRA_MAX_AGE
    if measure and (extra is None or not fresh):
        extra = measure_extra(protected=protected)
        state["extra_bytes"], state["extra_time"] = extra, now
    return first_size(used_bytes, packages, extra if isinstance(extra, int) else 0), state


def in_chroot():
    """True when / is not the root of process 1 (apt in the image build or
    in the installer's target). Unknown (no /proc) counts as a chroot: the
    restore point is then skipped, never forced."""
    try:
        a, b = os.stat("/"), os.stat("/proc/1/root/.")
    except OSError:
        return True
    return (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino)


# ------------------------------------------------------------ the list
def snapshot_time(item):
    """Epoch seconds of a listing() item, or None."""
    when = item.get("time")
    if isinstance(when, datetime.datetime):
        return when.timestamp()
    return None


def last_time(listing, state=None):
    """The newest of: any snapshot in the listing, the last attempt in the
    state ({"last_attempt": epoch}). None when there is neither."""
    times = [t for t in (snapshot_time(s) for s in listing or ()) if t is not None]
    attempt = (state or {}).get("last_attempt")
    if isinstance(attempt, (int, float)):
        times.append(float(attempt))
    return max(times) if times else None


def read_state(path=None):
    return load_json(path or STATE, {})


def write_state(data, path=None):
    save_json(path or STATE, data, 0o644)


def for_day(listing, day, now=None):
    """The restore point that brings the computer back to how it was on
    `day` (days ago: 1 = yesterday): the newest snapshot taken on that day,
    otherwise the newest one before it. None when there is none."""
    now = now or datetime.datetime.now()
    target = (now - datetime.timedelta(days=max(0, int(day)))).date()
    best = None
    for s in listing or ():
        when = s.get("time")
        if not isinstance(when, datetime.datetime) or when.date() > target:
            continue
        if best is None or when > best["time"]:
            best = s
    return best


def merge_excludes(config, protected):
    """Timeshift's configuration with the protected folders excluded, so a
    restore point never reads them and a restore never touches them
    (/etc/zeta/protected-paths). Returns (config, changed). Pure."""
    config = dict(config or {})
    current = config.get("exclude")
    current = list(current) if isinstance(current, list) else []
    changed = False
    for path in protected:
        path = os.path.normpath(str(path))
        if not path.startswith("/") or path == "/" or any(c in path for c in "\n*?["):
            continue
        entry = path.rstrip("/") + "/***"
        if entry not in current and path not in current:
            current.append(entry)
            changed = True
    config["exclude"] = current
    return config, changed


def read_protected(path=PROTECTED_LIST):
    """The folders of /etc/zeta/protected-paths (absolute paths only, as
    protected.entries reads them: a "# comment" after a path is ignored)."""
    from system import protected
    return protected.entries(path)


def under(path, tree):
    return path == tree or path.startswith(tree.rstrip("/") + "/")


def safe_entry(path):
    """`path`, or the nearest folder above it that Timeshift's patterns can
    name (no wildcard, newline or backslash): excluding a little more is
    fine, excluding nothing is not. None when only "/" would do."""
    path = os.path.normpath(str(path))
    while path not in ("/", "") and any(c in path for c in "\n*?[]\\"):
        path = os.path.dirname(path)
    return None if path in ("/", "", ".") else path


def excluded_paths(protected, mounts):
    """Everything a restore point must skip, as paths: the usual mount
    places, the protected folders and the mount points given. ValueError
    when one of them cannot be named without excluding the whole system.
    Pure."""
    out = []
    for path in list(ALWAYS_EXCLUDED) + list(protected) + list(mounts):
        if not str(path).startswith("/") or os.path.normpath(str(path)) == "/":
            continue
        entry = safe_entry(path)
        if entry is None:
            raise ValueError("cannot exclude %r from the snapshots" % path)
        if not any(under(entry, e) for e in out):
            out = [e for e in out if not under(e, entry)] + [entry]
    return out


def exclude_lines(paths):
    """The lines of exclude.list for `paths` (the same form as merge_excludes)."""
    return [p.rstrip("/") + "/***" for p in paths]


def protect_snapshot(folder, paths):
    """Add `paths` to the exclusion list kept in the restore point `folder`,
    so restoring it never writes over them. True when the list was changed."""
    listed = os.path.join(folder, EXCLUDE_LIST)
    if os.path.islink(listed) or not os.path.isfile(listed):
        return False
    with open(listed, encoding="utf-8", errors="surrogateescape") as f:
        text = f.read()
    have = set(text.splitlines())
    missing = [line for line in exclude_lines(paths) if line not in have]
    if not missing:
        return False
    from system import atomic_file          # keeps the permissions of the list
    with atomic_file(listed, errors="surrogateescape") as f:
        f.write(text + ("" if not text or text.endswith("\n") else "\n") + "\n".join(missing) + "\n")
    return True


def due(listing=None, now=None):
    """decide() with this computer's facts, as the logged-in user can read
    them (Settings and the updater; the helper does the same as root)."""
    import time
    import shutil
    from system import snapshots
    if listing is None:
        listing = snapshots.listing()
    now = now or time.time()
    on_ac, battery = power_state()
    state = read_state()
    fraction, free, used = disk_facts("/")
    size, _state = estimate_first(state, now, used)
    return decide(now, last_time(listing, state), fraction, on_ac, battery, free_bytes=free,
                  previous=bool(listing), first_size=size, is_enabled=enabled(),
                  live=snapshots.is_live(), timeshift=shutil.which("timeshift") is not None)


# ------------------------------------------------------------ going back
def restore_command(name, *, target_device=None, snapshot_device=None, grub_device=None):
    """Timeshift's command that restores the restore point `name` (pure).

    target_device: the system partition to restore onto (None: the running
    system); snapshot_device: the partition that holds the restore points
    (None: Timeshift's own choice); grub_device: the disk where GRUB is
    installed again (None: the boot loader is left as it is, the restore
    point brings back /boot with its kernels and menu). ValueError when an
    argument is not a restore point name or a device."""
    if not NAME_RE.match(str(name)):
        raise ValueError("not a restore point name: %r" % (name,))
    argv = [TIMESHIFT, "--restore", "--snapshot", name]
    for option, device in (("--target-device", target_device), ("--snapshot-device", snapshot_device),
                           ("--grub-device", grub_device)):
        if device is None:
            continue
        if not DEVICE_RE.match(str(device)) or ".." in str(device):
            raise ValueError("not a device: %r" % (device,))
        argv += [option, device]
    if grub_device is None:
        argv.append("--skip-grub")
    return argv + ["--scripted", "--yes"]


def listing_on(root):
    """The restore points of the system whose root partition is mounted at
    `root` (the live USB's repair tool), as snapshots.listing() gives them."""
    from system import snapshots
    return snapshots.listing(os.path.join(root, SNAPSHOTS))


def restore_onto(name, target_device, root, *, grub_device=None, run=subprocess.run):
    """Restore the restore point `name` onto an installed system that does
    not start, from the live USB (root only; the caller has asked the user).

    target_device: that system's root partition (/dev/sda2, /dev/nvme0n1p2,
    or /dev/mapper/NAME of an opened encrypted disk); root: where that
    partition is mounted now, to find the restore point and the system's
    protected folders; grub_device: the disk to install GRUB on again (e.g.
    /dev/sda), None to leave the boot loader as it is. Only restore points
    kept on that partition (/timeshift/snapshots) are restored.

    Before Timeshift runs, the protected folders of that system and the
    usual mount places are added to the restore point's exclusion list.
    Blocks for minutes. Returns (ok, detail): detail is a short technical
    text for the log (English), the caller shows its own message."""
    try:
        argv = restore_command(name, target_device=target_device, snapshot_device=target_device,
                               grub_device=grub_device)
    except ValueError as e:
        return False, str(e)
    folder = os.path.join(root, SNAPSHOTS, name)
    if not os.path.isfile(os.path.join(folder, "info.json")):
        return False, "no restore point %s in %s" % (name, os.path.join(root, SNAPSHOTS))
    try:
        protect_snapshot(folder, excluded_paths(read_protected(os.path.join(root, PROTECTED_LIST[1:])), ()))
    except (OSError, ValueError) as e:
        return False, "protected folders not excluded: %s" % e
    try:
        r = run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=RESTORE_TIMEOUT,
                env=dict(os.environ, LC_ALL="C.UTF-8", LANGUAGE="C"))
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    detail = ((r.stdout or "")[-600:] + (r.stderr or "")[-600:]).strip()
    return r.returncode == 0, detail


# ------------------------------------------------------------ «go back to yesterday»
# ZETA's voice command, and the notification after an update that broke
# something, open Settings > Backup with the restore point already shown:
# they leave its name here (the user's cache, a few minutes); nothing is
# restored without the user's own click and confirmation there.
CHOICE_MAX_AGE = 300


def _choice_path():
    return os.path.join(os.path.expanduser("~"), ".cache", "zeta", "restore-choice.json")


def write_choice(name, now=None, ask=False):
    """ask: the page opens the confirmation of the restore at once."""
    import time
    save_json(_choice_path(), {"name": str(name), "time": now or time.time(), "ask": bool(ask)}, 0o600)


def take_choice(now=None, max_age=CHOICE_MAX_AGE):
    """The restore point chosen a moment ago, read once (the file is
    removed): {"name": str, "ask": bool}, or None."""
    import time
    path = _choice_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    if not isinstance(data, dict):
        return None
    when = data.get("time")
    if not isinstance(when, (int, float)) or abs((now or time.time()) - when) > max_age:
        return None
    name = str(data.get("name") or "")
    return {"name": name, "ask": data.get("ask") is True} if name else None
