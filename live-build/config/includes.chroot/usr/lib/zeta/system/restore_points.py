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

Everything here is pure or reads files anyone can read, so Settings, the
voice commands and the tests use the same rules as the root helper.
"""
import datetime
import glob
import json
import os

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
    import subprocess
    total = 0
    for tree in trees:
        if not os.path.isdir(tree) or os.path.islink(tree):
            continue
        if any(tree == p or tree.startswith(p.rstrip("/") + "/") or p.startswith(tree.rstrip("/") + "/")
               for p in protected):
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


def to_prune(listing, keep=KEEP):
    """Names of the automatic snapshots beyond the newest `keep` (listing as
    snapshots.listing() gives it, any order). The others are never pruned."""
    auto = sorted((s for s in listing if s.get("auto")), key=lambda s: s["name"], reverse=True)
    return [s["name"] for s in auto[keep:]]


def read_state(path=None):
    try:
        with open(path or STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(data, path=None):
    path = path or STATE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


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


# ------------------------------------------------------------ «go back to yesterday»
# ZETA's voice command opens Settings > Backup with the restore point it
# found already shown: it leaves its name here (the user's cache, a few
# minutes); nothing is restored without the user's own click there.
CHOICE_MAX_AGE = 300


def _choice_path():
    return os.path.join(os.path.expanduser("~"), ".cache", "zeta", "restore-choice.json")


def write_choice(name, now=None):
    import time
    path = _choice_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"name": str(name), "time": now or time.time()}, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def take_choice(now=None, max_age=CHOICE_MAX_AGE):
    """The restore point name ZETA chose a moment ago, read once (the file
    is removed), or None."""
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
    return name or None
