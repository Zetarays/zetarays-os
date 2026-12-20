# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: system snapshots (Timeshift, rsync mode on ext4).

A snapshot is a copy of the system files (not the personal folders) that
Timeshift can bring back if an update or a change breaks something. Taking
one needs the administrator: /usr/libexec/zeta-snapshot does it through
pkexec, with a fixed set of arguments. Reading the list needs no password:
Timeshift keeps each snapshot in /timeshift/snapshots/<date>/ with an
info.json readable by everyone.

Going back to a snapshot (6.0) has its own helper,
/usr/libexec/zeta-snapshot-restore, with its own PolicyKit action: the
password is asked every time, never kept from an earlier snapshot.

Used by Settings > Backup and by Software Update. Since 5.0 the automatic
snapshot before updates ("restore point") is taken by the APT hook for any
apt run (system/restore_points.py); Software Update takes its own only on a
system without the hook.
"""
import datetime
import os
import shutil
import subprocess

from i18n import language, tr
from system import load_json, root_helper

HELPER = "/usr/libexec/zeta-snapshot"
RESTORE_HELPER = "/usr/libexec/zeta-snapshot-restore"
SNAPSHOT_DIR = "/timeshift/snapshots"
PREF = os.path.expanduser("~/.config/zeta/snapshot-before-update")
LIVE_MEDIUM = "/run/live/medium"
# the description written by the helper: it tells the automatic snapshots
# (kept to the last five) from the ones the user asked for
AUTO_COMMENT = "ZETA RAYS: before update"
MANUAL_COMMENT = "ZETA RAYS: created in Settings"


def is_live():
    return os.path.exists(LIVE_MEDIUM)


def installed():
    return shutil.which("timeshift") is not None and os.access(HELPER, os.X_OK)


def before_update_enabled():
    """The user's choice in Settings > Backup (off unless turned on)."""
    try:
        with open(PREF, encoding="utf-8") as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def before_update_wanted():
    """Software Update takes a snapshot first only when it can work: an
    installed system, Timeshift present and the option turned on, and no
    APT hook doing it already (5.0: the hook makes the restore point for
    every apt run, the updater's included)."""
    from system import restore_points
    if restore_points.hook_installed():
        return False
    return before_update_enabled() and installed() and not is_live()


def set_automatic(on):
    """The switch "Automatic restore points" (Settings > Backup), system
    wide, through pkexec. Returns (ok, message); message None when the
    password window was closed."""
    if not os.access(HELPER, os.X_OK):
        return False, tr("Timeshift is not installed.")
    try:
        r = subprocess.run(["pkexec", HELPER, "--lang=%s" % language(), "auto",
                            "on" if on else "off"], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode in (126, 127) and not r.stdout.strip():
        return False, None
    return r.returncode == 0, None if r.returncode == 0 else tr("Not changed.")


def listing(folder=None):
    """[{"name", "time" (datetime or None), "comment", "auto", "manual"}], newest first,
    of the snapshots in `folder` (Timeshift's folder of this system by default).

    Empty when there is no snapshot or the folder cannot be read."""
    folder = folder or SNAPSHOT_DIR
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        info = load_json(os.path.join(folder, name, "info.json"), {})
        when = None
        try:
            when = datetime.datetime.fromtimestamp(int(info.get("created", "")))
        except (TypeError, ValueError, OverflowError, OSError):
            try:
                when = datetime.datetime.strptime(name, "%Y-%m-%d_%H-%M-%S")
            except ValueError:
                pass
        comment = str(info.get("comments", "") or "")
        out.append({"name": name, "time": when, "comment": comment,
                    "auto": comment == AUTO_COMMENT, "manual": comment == MANUAL_COMMENT})
    out.sort(key=lambda s: s["name"], reverse=True)
    return out


def create(kind):
    """Take a snapshot now ("manual" or "before-update"). Blocks: call it in a
    thread. Returns (ok, message); message is None when the user closed the
    password window."""
    if kind not in ("manual", "before-update"):
        return False, tr("Unknown action.")
    if is_live():
        return False, tr("Snapshots need ZETA RAYS installed on the computer.")
    if not installed():
        return False, tr("Timeshift is not installed.")
    return _helper_message(root_helper.call(HELPER, "create", kind, timeout=3 * 3600,
                                            failed=tr("The snapshot could not be created.")),
                           tr("Snapshot created."))


def restore(name):
    """Bring the system files back to the snapshot `name`; the computer then
    restarts. Blocks for minutes: call it in a thread. Returns (ok, message);
    message None when the password window was closed."""
    if is_live():
        return False, tr("Snapshots need ZETA RAYS installed on the computer.")
    if not shutil.which("timeshift") or not os.access(RESTORE_HELPER, os.X_OK):
        return False, tr("Timeshift is not installed.")
    return _helper_message(root_helper.call(RESTORE_HELPER, name, timeout=4 * 3600,
                                            failed=tr("The system could not be restored.")),
                           tr("Restored. The computer is restarting."))


def _helper_message(result, done_text):
    """(ok, message) from root_helper.call's (ok, outcome): message None
    when the password window was closed."""
    ok, outcome = result
    if outcome is None:
        return False, None
    return (True, done_text) if ok else (False, outcome["error"])
