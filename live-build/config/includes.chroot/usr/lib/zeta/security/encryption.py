# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: disk encryption (6.0). What the encrypted system disk looks
like, and the commands that add a recovery key or the security chip (TPM)
unlock to it.

Pure functions (parsing and command lists) are tested outside the system
with fake outputs (tools/tests/test_disk_encryption.py); only read_status()
and the runner in /usr/libexec/zeta-disk-encryption touch the real disks.

How ZETA RAYS installs an encrypted system (etc/calamares/modules/partition.conf):
LUKS1 for the system volume and the swap, /boot on its own unencrypted
partition. The password is asked once, by the initramfs; the swap shares it
(/usr/local/libexec/zeta-crypt-target). A system whose /boot lives inside the
encrypted volume (manual partitioning) is opened by GRUB instead: the chip
cannot help there, since GRUB asks for the password before anything else runs.

The "system volumes" are the open LUKS volumes listed in /etc/crypttab: an
external drive unlocked by hand is never touched.
"""
import json
import os
import re
import secrets
import subprocess

HELPER = "/usr/libexec/zeta-disk-encryption"
STATE = "/var/lib/zeta/disk-encryption.json"
TPM_PACKAGES = ("clevis-luks", "clevis-tpm2", "clevis-initramfs")
# PCR 7 measures the Secure Boot state and its keys: the chip gives the key
# only to this computer, booted with the same Secure Boot settings. A firmware
# update or a change in Secure Boot changes it, and the password is asked.
TPM_PIN = json.dumps({"pcr_bank": "sha256", "pcr_ids": "7"}, separators=(",", ":"))
# GRUB derives PBKDF2 keys several times slower than Linux: one second here
# is plenty for a 48-digit key (159 bits) and keeps the boot menu usable when
# GRUB opens the disk.
KEY_ITER_MS = "1000"
SHARED_KEY_ID = "zetarays"


# ---------------------------------------------------------------- layout

def _walk(devices, parent=None):
    for d in devices or ():
        yield d, parent
        yield from _walk(d.get("children"), d)


def _mounts(dev):
    return [m for m in (dev.get("mountpoints") or [dev.get("mountpoint")]) if m]


def layout(lsblk_json, crypttab_text=""):
    """The encrypted volumes from «lsblk -J -o NAME,PATH,TYPE,FSTYPE,FSVER,UUID,MOUNTPOINTS».

    {"encrypted": the root file system is inside a LUKS volume,
     "boot_encrypted": /boot is inside one too (GRUB asks the password),
     "version": LUKS version of the root volume ("1", "2" or ""),
     "volumes": [{"device", "uuid", "version", "mapper", "use"}]}
    use: "root", "swap", "boot", a mount point, or "" (open, not mounted).
    With crypttab_text, only the volumes it lists are kept (system volumes)."""
    try:
        devices = json.loads(lsblk_json).get("blockdevices") or []
    except (ValueError, AttributeError):
        devices = []
    listed = crypttab_sources(crypttab_text) if crypttab_text else None
    volumes, boot_mounted, boot_in_crypt = [], False, False
    for dev, parent in _walk(devices):
        mounts = _mounts(dev)
        if "/boot" in mounts:
            boot_mounted = True
            boot_in_crypt = boot_in_crypt or _inside_crypt(devices, dev)
        if dev.get("type") != "crypt" or not parent or parent.get("fstype") != "crypto_LUKS":
            continue
        if listed is not None and not ({parent.get("path"), "UUID=%s" % parent.get("uuid")} & listed):
            continue
        inner = [m for d, _p in _walk([dev]) for m in _mounts(d)]
        use = ("root" if "/" in inner else "swap" if "[SWAP]" in inner
               else "boot" if "/boot" in inner else (inner[0] if inner else ""))
        volumes.append({"device": parent.get("path"), "uuid": parent.get("uuid") or "",
                        "version": str(parent.get("fsver") or ""), "mapper": dev.get("path"),
                        "use": use})
    root = next((v for v in volumes if v["use"] == "root"), None)
    return {"encrypted": root is not None,
            "boot_encrypted": bool(root) and (boot_in_crypt or not boot_mounted),
            "version": root["version"] if root else "",
            "volumes": volumes}


def _inside_crypt(devices, target):
    """True when target sits below a crypt device."""
    def search(nodes, crypt):
        for d in nodes or ():
            here = crypt or d.get("type") == "crypt"
            if d is target:
                return here
            found = search(d.get("children"), here)
            if found is not None:
                return found
        return None
    return bool(search(devices, False))


# ---------------------------------------------------------------- crypttab

def parse_crypttab(text):
    """[[name, source, key, options], ...] (comments and blank lines left out)."""
    rows = []
    for line in text.splitlines():
        f = line.split()
        if not f or f[0].startswith("#") or len(f) < 2:
            continue
        rows.append([f[0], f[1], f[2] if len(f) > 2 else "none", f[3] if len(f) > 3 else ""])
    return rows


def crypttab_sources(text):
    return {row[1] for row in parse_crypttab(text)}


def fstab_uses(text):
    """{mapper name: "/" mount point or "swap"} for the /dev/mapper devices in fstab."""
    uses = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) < 3 or f[0].startswith("#") or not f[0].startswith("/dev/mapper/"):
            continue
        uses[f[0][len("/dev/mapper/"):]] = "swap" if f[2] == "swap" else f[1]
    return uses


def _with_options(options, *extra):
    parts = [o for o in options.split(",") if o]
    if not any(o in ("luks", "plain", "tcrypt", "bitlk") or o.startswith("type=") for o in parts):
        parts.insert(0, "luks")
    for o in extra:
        if o.startswith("keyscript="):
            # one keyscript only: the installer writes the swap with
            # keyscript=/bin/cat, which the shared prompt replaces
            parts = [p for p in parts if not p.startswith("keyscript=")]
        if o not in parts:
            parts.append(o)
    return ",".join(parts)


def installed_target_plan(crypttab_text, fstab_text):
    """What the installer's last steps change in a new encrypted system.

    Returns (new crypttab text or None, root key kind): kind "keyfile" when
    the root volume opens with /crypto_keyfile.bin (GRUB asked the password:
    Debian's initramfs takes that key file only with KEYFILE_PATTERN set),
    "password" when the initramfs asks for it, None when the root is not
    encrypted. With "password", every other system volume in crypttab that
    has no key of its own (the swap) shares the one prompt: decrypt_keyctl
    keeps the password in the kernel keyring for 60 s, and those volumes are
    opened in the initramfs too, where the keyscript runs (systemd ignores
    keyscript=)."""
    rows = parse_crypttab(crypttab_text)
    uses = fstab_uses(fstab_text)
    root = next((r for r in rows if uses.get(r[0]) == "/"), None)
    if root is None:
        return None, None
    if root[2] == "/crypto_keyfile.bin":
        return None, "keyfile"
    if root[2] == SHARED_KEY_ID:
        return None, "password"                         # done already
    if root[2] != "none":
        return None, None
    shared = [r for r in rows if r[2] == "none" and r[0] in uses]
    if len(shared) < 2:
        return None, "password"
    out = []
    for line in crypttab_text.splitlines():
        f = line.split()
        row = next((r for r in shared if f and r[0] == f[0]), None)
        if row is None:
            out.append(line)
            continue
        extra = ["keyscript=decrypt_keyctl"] + ([] if row is root else ["initramfs"])
        out.append("%s %s %s %s" % (row[0], row[1], SHARED_KEY_ID, _with_options(row[3], *extra)))
    return "\n".join(out) + "\n", "password"


def with_setting(text, name, value):
    """A shell-style config text with NAME=value set once (replacing any line
    that sets it, commented or not)."""
    line = '%s="%s"' % (name, value)
    pattern = re.compile(r"^\s*#?\s*%s=" % re.escape(name))
    lines = [ln for ln in text.splitlines() if not pattern.match(ln)]
    return "\n".join(lines + [line]) + "\n"


# ---------------------------------------------------------------- headers

def parse_luks_dump(text):
    """«cryptsetup luksDump DEV»: {"version": "1"|"2", "slots": {n: salt head}, "tokens": {n: type}}.
    The salt head (first line of hex) tells one key slot from a new one in the same place."""
    version, slots, tokens = "", {}, {}
    section, current = "", None
    for line in text.splitlines():
        m = re.match(r"Version:\s*(\d+)", line)
        if m:
            version = m.group(1)
            continue
        m = re.match(r"Key Slot (\d+): ENABLED", line)            # LUKS1
        if m:
            current = int(m.group(1))
            slots[current] = ""
            continue
        if re.match(r"Key Slot \d+: DISABLED", line):
            current = None
            continue
        m = re.match(r"([A-Z][\w ]*):\s*$", line)                  # LUKS2 sections
        if m:
            section, current = m.group(1), None
            continue
        m = re.match(r"  (\d+): (\S+)", line)
        if m and section == "Keyslots":
            current = int(m.group(1))
            slots[current] = ""
            continue
        if m and section == "Tokens":
            tokens[int(m.group(1))] = m.group(2)
            continue
        m = re.match(r"\s+Salt:\s*([0-9a-f ]+)$", line)
        if m and current is not None and not slots[current]:
            slots[current] = m.group(1).replace(" ", "")
    return {"version": version, "slots": slots, "tokens": tokens}


def parse_clevis_list(text):
    """«clevis luks list -d DEV»: {slot: pin}, e.g. {1: "tpm2"}."""
    found = {}
    for line in text.splitlines():
        m = re.match(r"(\d+): (\w+)", line.strip())
        if m:
            found[int(m.group(1))] = m.group(2)
    return found


def tpm_chip(sysfs="/sys/class/tpm"):
    """A TPM 2.0 chip the kernel can use."""
    try:
        for name in os.listdir(sysfs):
            with open(os.path.join(sysfs, name, "tpm_version_major"), encoding="ascii") as f:
                if f.read().strip() == "2":
                    return True
    except OSError:
        pass
    return False


# ---------------------------------------------------------------- commands

def new_recovery_key(randbelow=secrets.randbelow):
    """48 digits in 8 groups: 159 bits, and digits are where every keyboard
    layout puts them (the boot prompt may not know the user's layout)."""
    return "-".join("%06d" % randbelow(10 ** 6) for _ in range(8))


def test_key_cmd(device):
    return ["cryptsetup", "open", "--test-passphrase", "--key-file=-", device]


def add_key_cmd(device, version, new_key_file):
    """luksAddKey with the current password on stdin. PBKDF2 also on LUKS2:
    GRUB 2.12 cannot open an Argon2 key slot."""
    pbkdf = ["--pbkdf", "pbkdf2"] if version == "2" else []
    return (["cryptsetup", "luksAddKey", "--key-file=-", "--iter-time", KEY_ITER_MS]
            + pbkdf + [device, new_key_file])


def kill_slot_cmd(device, slot):
    return ["cryptsetup", "luksKillSlot", "--key-file=-", device, str(int(slot))]


def dump_cmd(device):
    return ["cryptsetup", "luksDump", device]


def clevis_bind_cmd(device):
    return ["clevis", "luks", "bind", "-f", "-y", "-k", "-", "-d", device, "tpm2", TPM_PIN]


def clevis_unbind_cmd(device, slot):
    return ["clevis", "luks", "unbind", "-f", "-d", device, "-s", str(int(slot))]


def clevis_list_cmd(device):
    return ["clevis", "luks", "list", "-d", device]


def recovery_present(state, dumps):
    """The recovery key recorded in STATE is still in every volume it was
    added to (same slot, same salt): a header restored from elsewhere or a
    slot reused by another key does not count."""
    slots = (state or {}).get("slots") or {}
    if not slots:
        return False
    for uuid, rec in slots.items():
        dump = dumps.get(uuid)
        if not dump or dump["slots"].get(rec.get("slot")) != rec.get("salt"):
            return False
    return True


# ---------------------------------------------------------------- reading

def read_status():
    """The state for Settings, through the read-only «status» of the helper
    (sudo without a password for administrators: the LUKS headers can only be
    read by root). Without it, what lsblk shows: recovery key and chip unknown."""
    try:
        p = subprocess.run(["sudo", "-n", HELPER, "status"], capture_output=True, text=True,
                           timeout=20, stdin=subprocess.DEVNULL)
        data = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        data = None
    if isinstance(data, dict):
        return data
    lay = layout(lsblk())
    return {"encrypted": lay["encrypted"], "boot_encrypted": lay["boot_encrypted"],
            "version": lay["version"], "volumes": len(lay["volumes"]),
            "tpm_chip": tpm_chip(), "recovery": None, "tpm": None}


def lsblk():
    try:
        return subprocess.run(["lsblk", "-J", "-o", "NAME,PATH,TYPE,FSTYPE,FSVER,UUID,MOUNTPOINTS"],
                              capture_output=True, text=True, timeout=10,
                              env=dict(os.environ, LC_ALL="C")).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
