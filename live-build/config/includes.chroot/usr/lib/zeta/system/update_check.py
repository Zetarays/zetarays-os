# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the quick check after each package change (6.0).

When apt, Software Update (PackageKit) or the automatic security updates
have changed packages, the APT hook /etc/apt/apt.conf.d/81zeta-update-check
(DPkg::Post-Invoke) starts zeta-update-check.service, a oneshot run as root
by /usr/libexec/zeta-update-check. It waits until apt and dpkg have let go
of their locks, then runs the essentials of the self-test (the same checks
as `zeta-selftest core`):

  packages   no package left half installed (dpkg --audit)
  boot       every kernel in /boot has its initramfs, and the GRUB menu
             lists it
  programs   the compositor, the bar, the lock screen, the login screen and
             Python are there and find every library and symbol they need
             (ldd -r)
  python     ZETA RAYS's own code, GTK and libadwaita load
  services   the login screen, the network, D-Bus, logins and PolicyKit
             have not failed

A failure is checked once more a little later (a service may be restarting,
another apt run may have begun): only what fails twice counts. Then
/var/lib/zeta/update-problem.json says what failed and which restore point
was made before the change (the newest one, usually the APT hook's); when
everything passes the file is removed. Either way /run/zeta-events/update
is rewritten: each user's zeta-update-event.path (systemd's inotify, no
process of ours waits) starts zeta-update-notice.service, which shows
"Something broke after the update" with "Go back to before the update".
That opens Settings > Backup with the restore point chosen and asks to
confirm; nothing is restored by itself. A problem found while nobody was
logged in is told at the next login (zeta-session), once per user. Going
back brings /var/lib/zeta back as it was, so the problem file goes with it.
"""
import os
import re
import time

from i18n import ntr, tr
from system import load_json, run, save_json, tool

CHECKS = ("packages", "boot", "programs", "python", "services")
PROBLEM = "/var/lib/zeta/update-problem.json"
EVENT = "/run/zeta-events/update"
BOOT = "/boot"
GRUB_CFG = "/boot/grub/grub.cfg"
DPKG_LOCKS = ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock")
WAIT_MAX = 45 * 60              # apt may be running a long transaction
RECHECK_AFTER = 20              # seconds before a failure is checked again
# the programs without which there is no desktop to log into
DESKTOP_PROGRAMS = ("Hyprland", "waybar", "hyprlock", "sddm", "python3")
CORE_UNITS = ("sddm.service", "NetworkManager.service", "dbus.service", "systemd-logind.service",
              "polkit.service")
PYTHON_PROBE = ("import sys; sys.path.insert(0, '/usr/lib/zeta'); import gi; "
                "gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); "
                "from gi.repository import Adw, Gtk; import i18n, system, system.restore_points")
_KERNEL = re.compile(r"^vmlinuz-(.+)$")


# ------------------------------------------------------------ what the commands say (pure)
def audit_problems(text):
    """The lines of `dpkg --audit` (nothing when every package is complete)."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def boot_problems(names, sizes, grub_text):
    """Kernels of /boot without a usable initramfs, or missing from the GRUB
    menu. names: the files in /boot; sizes: {name: bytes}; grub_text: the
    menu, or None when there is none to read. No kernel at all is a problem
    too. Returns ["initrd.img-VERSION", "menu: VERSION", ...]."""
    versions = sorted(m.group(1) for m in map(_KERNEL.match, names) if m)
    if not versions:
        return ["vmlinuz"]
    out = []
    for version in versions:
        initrd = "initrd.img-" + version
        if not sizes.get(initrd):
            out.append(initrd)
        if grub_text is not None and "vmlinuz-" + version not in grub_text:
            out.append("menu: " + version)
    return out


def ldd_problems(text):
    """The lines of `ldd -r` that mean the program cannot start or will
    crash: a library not found, a symbol no library has."""
    return [line.strip() for line in (text or "").splitlines()
            if "not found" in line or "undefined symbol" in line]


def failed_units(units, text):
    """The units `systemctl is-failed UNIT...` (one state per line, in
    order) reports as failed."""
    states = (text or "").split()
    return [u for u, state in zip(units, states) if state == "failed"]


# ------------------------------------------------------------ the checks
def check_packages():
    found = audit_problems(run([tool("dpkg"), "--audit"], timeout=60))
    return not found, "; ".join(found[:3])


def check_boot(boot=BOOT, grub_cfg=GRUB_CFG):
    try:
        names = os.listdir(boot)
    except OSError as e:
        return False, str(e)
    sizes = {}
    for name in names:
        try:
            sizes[name] = os.path.getsize(os.path.join(boot, name))
        except OSError:
            sizes[name] = 0
    try:
        with open(grub_cfg, encoding="utf-8", errors="replace") as f:
            grub_text = f.read()
    except OSError:
        grub_text = None             # no GRUB menu here (or not readable): not judged
    found = boot_problems(names, sizes, grub_text)
    return not found, ", ".join(found)


def check_programs(programs=DESKTOP_PROGRAMS):
    found = []
    for name in programs:
        path = tool(name)
        if not os.path.isabs(path):
            found.append(tr("missing: {names}").format(names=name))
            continue
        problems = ldd_problems(run(["ldd", "-r", path], timeout=60, stderr=True))
        if problems:
            found.append("%s: %s" % (name, problems[0]))
    return not found, "; ".join(found)


def check_python():
    ok = run([tool("python3"), "-I", "-c", PYTHON_PROBE], timeout=60, check=True) is not None
    return ok, "" if ok else "python3, GTK 4, libadwaita"


def check_services(units=CORE_UNITS):
    found = failed_units(units, run(["systemctl", "is-failed"] + list(units), timeout=30))
    return not found, ", ".join(found)


RUNNERS = {"packages": check_packages, "boot": check_boot, "programs": check_programs,
           "python": check_python, "services": check_services}


def failures(keys=CHECKS):
    """[(check key, detail)] of the checks that fail now."""
    out = []
    for key in keys:
        try:
            ok, detail = RUNNERS[key]()
        except Exception as e:  # noqa: BLE001 - a check that cannot run is a failed check
            ok, detail = False, repr(e)
        if not ok:
            out.append((key, detail))
    return out


def confirmed_failures(wait=None, sleep=time.sleep):
    """failures(), and those checked again after RECHECK_AFTER seconds and
    the package manager's locks: only what fails both times."""
    wait = wait or wait_for_package_manager
    first = failures()
    if not first:
        return []
    sleep(RECHECK_AFTER)
    wait()
    return failures([key for key, _detail in first])


def locks_free(locks=DPKG_LOCKS, wait=False):
    """True when apt and dpkg hold none of their locks: the one probe (this
    module and zeta-watch). Each lock is opened read-only and taken shared,
    then given back at once: that works under ProtectSystem=strict too, and
    is refused while apt or dpkg holds theirs. wait: block until it is free
    (no polling) instead of answering at once."""
    import fcntl
    for path in locks:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            fcntl.lockf(fd, fcntl.LOCK_SH | (0 if wait else fcntl.LOCK_NB))
            fcntl.lockf(fd, fcntl.LOCK_UN)
        except OSError:                      # held, or the wait timed out
            return False
        finally:
            os.close(fd)
    return True


def wait_for_package_manager(timeout=WAIT_MAX, locks=DPKG_LOCKS):
    """Block until apt and dpkg have let go of their locks, at most
    `timeout` seconds. True when they are free."""
    import signal

    def expired(*_args):
        raise TimeoutError
    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(timeout)
    try:
        return locks_free(locks, wait=True)
    except TimeoutError:
        return False
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# ------------------------------------------------------------ the problem file
def restore_point_before(listing, started):
    """The newest restore point made before `started` (epoch), or None."""
    from system.restore_points import snapshot_time
    before = [s for s in listing or () if (snapshot_time(s) or started) < started]
    return max(before, key=snapshot_time) if before else None


def problem_record(failed, point, now):
    """The content of the problem file (pure)."""
    from system.restore_points import snapshot_time
    return {"time": now, "failed": [{"check": k, "detail": str(d)[:300]} for k, d in failed],
            "restore_point": point["name"] if point else "",
            "restore_time": snapshot_time(point) if point else None}


def save_problem(record, path=PROBLEM):
    """Write the problem file, or remove it when record is None."""
    if record is None:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    save_json(path, record, 0o644)


def read_problem(path=PROBLEM):
    """The problem file as a dict, or None (none, or not readable)."""
    data = load_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("time"), (int, float)):
        return None
    if not isinstance(data.get("failed"), list):
        return None
    return data


def failed_keys(record):
    return [item.get("check") for item in record.get("failed", []) if isinstance(item, dict)
            and item.get("check") in CHECKS]


def signal_users(path=EVENT):
    """Rewrite the event file the users' path units watch (root only; the
    folder is made by root, so no user can put a link there)."""
    folder = os.path.dirname(path)
    if os.path.islink(folder):
        return False
    try:
        os.makedirs(folder, mode=0o755, exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write("%d update\n" % time.time())
    except OSError:
        return False
    return True


# ------------------------------------------------------------ words for the user
def describe(key):
    return {
        "packages": tr("some packages were not installed completely"),
        "boot": tr("a kernel is missing its boot files"),
        "programs": tr("a program of the desktop cannot start"),
        "python": tr("the ZETA RAYS apps cannot start"),
        "services": tr("a core service stopped working"),
    }.get(key, key)


def summary(record):
    """One sentence with what failed, for the notification and Settings."""
    keys = failed_keys(record)
    text = "; ".join(describe(k) for k in keys) or tr("a check failed")
    return text[:1].upper() + text[1:] + "."


def passed_text():
    n = len(CHECKS)
    return ntr("{n} check passed", "{n} checks passed", n).format(n=n)


def should_notify(record, seen):
    """True when the problem `record` was not told to this user yet (seen:
    the time of the last problem told, as text, or None). Pure."""
    return record is not None and seen != str(record["time"])
