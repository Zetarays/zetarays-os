# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: fingerprint sign-in (5.0), with fprintd.

Shown in Settings > Account only when the computer has a reader fprintd
knows. Three uses, each one a choice of the user, and the password always
keeps working:

  - fingers: enroll (fprintd-enroll -f FINGER, the user's own password is
    asked by polkit) and delete (fprintd-delete USER -f FINGER);
  - the lock screen: hyprlock (0.9.6, trixie-backports) talks to fprintd
    itself when `auth:fingerprint:enabled = true` is in
    ~/.config/hypr/hyprlock.conf; its password field stays (PAM). The
    lines are a marked block this module writes and removes;
  - administrator prompts (sudo, pkexec / the password windows): the PAM
    profile /usr/share/pam-configs/zeta-fingerprint, turned on and off with
    pam-auth-update by /usr/libexec/zeta-fingerprint (pkexec). It asks for
    the finger only in the sudo, sudo-i and polkit-1 services; after one
    try or 10 seconds the password is asked as before. The login screen
    always wants the password (it also opens the keyring), and the disk
    encryption password is never involved.

The parsers are pure (tests: tools/tests/test_safety.py).
"""
import os
import re

from i18n import tr

from . import run

PAM_PROFILE = "/usr/share/pam-configs/zeta-fingerprint"
COMMON_AUTH = "/etc/pam.d/common-auth"
HELPER = "/usr/libexec/zeta-fingerprint"
BLOCK_BEGIN = "# zeta-fingerprint begin (Settings > Account > Fingerprint)"
BLOCK_END = "# zeta-fingerprint end"

FINGERS = ("right-index-finger", "left-index-finger", "right-thumb", "left-thumb",
           "right-middle-finger", "left-middle-finger", "right-ring-finger", "left-ring-finger",
           "right-little-finger", "left-little-finger")


def finger_name(finger):
    return {
        "right-index-finger": tr("Right index finger"), "left-index-finger": tr("Left index finger"),
        "right-thumb": tr("Right thumb"), "left-thumb": tr("Left thumb"),
        "right-middle-finger": tr("Right middle finger"),
        "left-middle-finger": tr("Left middle finger"),
        "right-ring-finger": tr("Right ring finger"), "left-ring-finger": tr("Left ring finger"),
        "right-little-finger": tr("Right little finger"),
        "left-little-finger": tr("Left little finger"),
    }.get(finger, finger)


# ------------------------------------------------------------ the reader
def parse_devices(busctl_out):
    """Device paths from `busctl call ... GetDevices` ("ao 1 "/net/..."")."""
    return re.findall(r'"(/net/reactivated/Fprint/Device/[^"]+)"', busctl_out or "")


def has_reader():
    """True when fprintd answers with at least one device (fprintd starts
    on demand and leaves by itself after a while)."""
    out = run(["busctl", "--system", "call", "net.reactivated.Fprint",
               "/net/reactivated/Fprint/Manager", "net.reactivated.Fprint.Manager",
               "GetDevices"], timeout=8)
    return bool(parse_devices(out))


# ------------------------------------------------------------ fingers
def parse_list(output):
    """The enrolled fingers from `fprintd-list USER`, in its order."""
    found = []
    for line in (output or "").splitlines():
        m = re.match(r"\s*-\s*#\d+:\s*([a-z-]+)\s*$", line)
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def enrolled(user):
    return parse_list(run(["fprintd-list", user], timeout=15))


def enroll_argv(finger):
    """The command of the enroll window. stdbuf: fprintd-enroll prints with
    stdio, which would hold the lines until the end through a pipe."""
    if finger not in FINGERS:
        raise ValueError(finger)
    return ["stdbuf", "-oL", "fprintd-enroll", "-f", finger]


def delete_argv(user, finger):
    if finger not in FINGERS or not re.fullmatch(r"[a-z_][a-z0-9_.-]*\$?", user or ""):
        raise ValueError(finger)
    return ["fprintd-delete", user, "-f", finger]


# fprintd's results while enrolling -> (kind, text shown)
def enroll_event(line):
    """(kind, text) for a line of fprintd-enroll: kind is "stage", "retry",
    "done", "failed" or None (lines to ignore)."""
    m = re.match(r"\s*Enroll result:\s*(\S+)", line or "")
    if not m:
        if re.match(r"\s*(failed to claim device|Impossible to enroll|EnrollStart failed)", line or ""):
            return "failed", tr("The fingerprint reader is busy or not allowed. Try again.")
        return None, None
    result = m.group(1)
    if result == "enroll-completed":
        return "done", tr("Fingerprint saved.")
    if result == "enroll-stage-passed":
        return "stage", tr("Good. Lift your finger and place it again.")
    retry = {"enroll-retry-scan": tr("Not read well: place your finger again."),
             "enroll-swipe-too-short": tr("Too fast: swipe your finger again, slowly."),
             "enroll-finger-not-centered": tr("Place your finger in the middle of the reader."),
             "enroll-remove-and-retry": tr("Lift your finger and try again.")}
    if result in retry:
        return "retry", retry[result]
    failed = {"enroll-duplicate": tr("This finger is already saved."),
              "enroll-data-full": tr("The reader has no room for more fingerprints."),
              "enroll-disconnected": tr("The fingerprint reader was disconnected.")}
    return "failed", failed.get(result, tr("The fingerprint could not be saved. Try again."))


# ------------------------------------------------------------ sudo and polkit
def admin_enabled(common_auth_text):
    """True when pam_fprintd is an active line of common-auth."""
    for line in (common_auth_text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "pam_fprintd.so" in line:
            return True
    return False


def admin_state():
    try:
        with open(COMMON_AUTH, encoding="utf-8") as f:
            return admin_enabled(f.read())
    except OSError:
        return False


def admin_available():
    return os.path.exists(PAM_PROFILE) and os.access(HELPER, os.X_OK)


# ------------------------------------------------------------ the lock screen
def _clean(text):
    """A value for hyprlock's config: one line, no comment sign, no braces."""
    return re.sub(r"[#{}\n\r]", "", str(text or "")).strip()


def hyprlock_block(ready, present):
    return "\n".join((
        BLOCK_BEGIN,
        "# hyprlock asks fprintd itself; the password keeps working",
        "auth:fingerprint:enabled = true",
        "auth:fingerprint:ready_message = " + _clean(ready),
        "auth:fingerprint:present_message = " + _clean(present),
        "label {",
        "    monitor =",
        "    text = $FPRINTPROMPT",
        "    color = rgba(138, 138, 142, 1.0)",
        "    font_size = 11",
        "    font_family = Roboto",
        "    position = 0, -195",
        "    halign = center",
        "    valign = center",
        "}",
        BLOCK_END,
    )) + "\n"


def hyprlock_enabled(text):
    return BLOCK_BEGIN in (text or "")


def hyprlock_text(text, enabled, ready="", present=""):
    """The lock screen's config with the block put in or taken out. The
    rest of the file is kept as it is."""
    text = text or ""
    lines, kept, inside = text.splitlines(keepends=True), [], False
    for line in lines:
        if line.rstrip("\n") == BLOCK_BEGIN:
            inside = True
            continue
        if inside:
            if line.rstrip("\n") == BLOCK_END:
                inside = False
            continue
        kept.append(line)
    out = "".join(kept)
    if enabled:
        if out and not out.endswith("\n"):
            out += "\n"
        out += ("\n" if out and not out.endswith("\n\n") else "") + hyprlock_block(ready, present)
    else:
        out = out.rstrip("\n") + "\n" if out.strip() else out
    return out


def hyprlock_path():
    return os.path.join(os.path.expanduser("~"), ".config", "hypr", "hyprlock.conf")


def set_lock_screen(enabled):
    """Write the block in the user's hyprlock.conf (it is read at the next
    lock). Returns True when done."""
    path = hyprlock_path()
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    new = hyprlock_text(text, enabled, tr("Touch the fingerprint reader to unlock"),
                        tr("Reading the fingerprint…"))
    if new == text:
        return True
    tmp = path + ".zeta-tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def lock_screen_state():
    try:
        with open(hyprlock_path(), encoding="utf-8") as f:
            return hyprlock_enabled(f.read())
    except OSError:
        return False
