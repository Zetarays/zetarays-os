# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: battery charge limit, «Keep the battery at 80%» (5.0).

Many laptops (ThinkPad, ASUS, Huawei, Dell, Framework, Samsung, LG, Toshiba,
MSI...) let the system stop the charge before 100%: a battery kept between
75% and 80% lasts more years. Linux shows it as

    /sys/class/power_supply/BAT*/charge_control_end_threshold    (stop at)
    /sys/class/power_supply/BAT*/charge_control_start_threshold  (start below; not on every model)

Where the end threshold is missing the feature is hidden. The choice lives
in /etc/zeta/battery.conf (`limit=80` or `limit=off`); writing it and the
thresholds needs root: /usr/libexec/zeta-battery-limit (through pkexec with
a fixed argv: `set 80` or `set off`). Many laptops forget the thresholds when
they are turned off, so the small unit zeta-battery-limit.service applies
the file again when a battery appears (at boot; a udev rule starts it, no
process stays running).

The functions take the sysfs folder as an argument, so the tests use a fake
one.
"""
import glob
import os

SYSFS = "/sys/class/power_supply"
CONF = "/etc/zeta/battery.conf"
HELPER = "/usr/libexec/zeta-battery-limit"
LIMIT = 80               # the only limit offered: the usual advice
START_GAP = 5            # charging starts again below 75%
END = "charge_control_end_threshold"
START = "charge_control_start_threshold"


def _read_int(path):
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def batteries(root=None):
    """The battery folders whose end threshold can be set, sorted."""
    found = []
    for d in sorted(glob.glob(os.path.join(root or SYSFS, "BAT*"))):
        if os.path.exists(os.path.join(d, END)):
            found.append(d)
    return found


def supported(root=None):
    return bool(batteries(root))


def current(root=None):
    """The end threshold of the first battery that has one, or None."""
    for d in batteries(root):
        value = _read_int(os.path.join(d, END))
        if value is not None:
            return value
    return None


def is_limited(root=None):
    value = current(root)
    return value is not None and value < 100


# ------------------------------------------------------------ the file
def parse_conf(text):
    """{"limit": 80} or {"limit": None} (off) from battery.conf; anything
    unknown means off."""
    limit = None
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" not in line:
            continue
        key, value = (x.strip().lower() for x in line.split("=", 1))
        if key == "limit":
            limit = int(value) if value.isdigit() and 50 <= int(value) <= 99 else None
    return {"limit": limit}


def conf_text(limit):
    return ("# ZETA RAYS: battery charge limit (Settings > Power & Battery).\n"
            "# Written by /usr/libexec/zeta-battery-limit; applied at boot.\n"
            "limit=%s\n" % (int(limit) if limit else "off"))


def read_conf(path=None):
    try:
        with open(path or CONF, encoding="utf-8") as f:
            return parse_conf(f.read())
    except OSError:
        return {"limit": None}


# ------------------------------------------------------------ writing
def targets(limit):
    """(end, start) for a limit (None = off: charge to 100%)."""
    if not limit:
        return 100, 0
    return int(limit), max(0, int(limit) - START_GAP)


def plan(battery, limit, now_start=None, has_start=True):
    """The writes for one battery folder, in an order the drivers accept:
    the start threshold must stay below the end one at every step, so when
    the new end is lower than the current start, the start is written first.
    [(path, value), ...]."""
    end, start = targets(limit)
    end_path, start_path = os.path.join(battery, END), os.path.join(battery, START)
    if not has_start:
        return [(end_path, end)]
    if now_start is not None and end <= now_start:
        return [(start_path, start), (end_path, end)]
    return [(end_path, end), (start_path, start)]


def apply(limit, root=None):
    """Write the thresholds of every battery that has them (root only).
    Returns (ok, errors): ok when every end threshold reads back as asked.
    A refused start threshold is only reported (some models have their own
    fixed rule for when to start)."""
    errors = []
    ok = bool(batteries(root))
    end, _start = targets(limit)
    for d in batteries(root):
        start_path = os.path.join(d, START)
        has_start = os.path.exists(start_path)
        for path, value in plan(d, limit, _read_int(start_path) if has_start else None, has_start):
            try:
                with open(path, "w", encoding="ascii") as f:
                    f.write("%d\n" % value)
            except OSError as e:
                errors.append("%s: %s" % (os.path.relpath(path, root or SYSFS), e.strerror or e))
        if _read_int(os.path.join(d, END)) != end:
            ok = False
    return ok, errors
