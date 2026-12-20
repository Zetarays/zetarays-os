#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for disk encryption (6.0, security/encryption.py and
/usr/libexec/zeta-disk-encryption): the encrypted volumes read from lsblk,
the installer's crypttab change, LUKS header and clevis parsing, the command
lists, and the recovery key flow against a fake cryptsetup. No real disk,
no root, no TPM.

    python3 tools/tests/test_disk_encryption.py
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ["LANG"] = "C"
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-disk-encryption-test-"))

from security import encryption as E  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def part(path, fstype="", fsver=None, uuid=None, mounts=(None,), children=None, kind="part"):
    d = {"name": os.path.basename(path), "path": path, "type": kind, "fstype": fstype or None,
         "fsver": fsver, "uuid": uuid, "mountpoints": list(mounts)}
    if children:
        d["children"] = children
    return d


def crypt(name, mounts):
    return part("/dev/mapper/" + name, kind="crypt", mounts=mounts)


def lsblk(*disks):
    return json.dumps({"blockdevices": list(disks)})


# ---------------------------------------------------------------- layout
AUTOMATIC = lsblk(
    part("/dev/sda", kind="disk", children=[
        part("/dev/sda1", "vfat", "FAT32", "AB-CD", ["/boot/efi"]),
        part("/dev/sda2", "ext4", "1.0", "b007", ["/boot"]),
        part("/dev/sda3", "crypto_LUKS", "1", "aaa", children=[crypt("luks-aaa", ["/"])]),
        part("/dev/sda4", "crypto_LUKS", "1", "bbb", children=[crypt("luks-bbb", ["[SWAP]"])]),
    ]),
    part("/dev/sdb", kind="disk", children=[
        part("/dev/sdb1", "crypto_LUKS", "2", "usb", children=[crypt("usb", ["/media/me/usb"])]),
    ]))
CRYPTTAB = "# written by the installer\nluks-aaa UUID=aaa none \nluks-bbb UUID=bbb none luks\n"

lay = E.layout(AUTOMATIC, CRYPTTAB)
check("automatic: encrypted", lay["encrypted"] and lay["version"] == "1", str(lay))
check("automatic: /boot apart, not encrypted", lay["boot_encrypted"] is False, str(lay))
check("automatic: system volumes only (no USB drive)",
      [(v["device"], v["use"]) for v in lay["volumes"]]
      == [("/dev/sda3", "root"), ("/dev/sda4", "swap")], str(lay["volumes"]))
every = E.layout(AUTOMATIC)
check("without crypttab every open volume", len(every["volumes"]) == 3, str(every["volumes"]))

MANUAL = lsblk(part("/dev/vda", kind="disk", children=[
    part("/dev/vda1", "vfat", mounts=["/boot/efi"]),
    part("/dev/vda2", "crypto_LUKS", "1", "ccc", children=[crypt("luks-ccc", ["/"])])]))
lay = E.layout(MANUAL)
check("manual: /boot inside the encrypted root", lay["encrypted"] and lay["boot_encrypted"], str(lay))

LVM = lsblk(part("/dev/nvme0n1", kind="disk", children=[
    part("/dev/nvme0n1p1", "vfat", mounts=["/boot/efi"]),
    part("/dev/nvme0n1p2", "crypto_LUKS", "2", "ddd", children=[
        part("/dev/mapper/cryptlvm", "LVM2_member", kind="crypt", children=[
            part("/dev/mapper/vg-root", "ext4", kind="lvm", mounts=["/"]),
            part("/dev/mapper/vg-boot", "ext4", kind="lvm", mounts=["/boot"])])])]))
lay = E.layout(LVM)
check("LVM in LUKS: root found below the crypt device",
      lay["encrypted"] and lay["version"] == "2" and lay["boot_encrypted"], str(lay))

PLAIN = lsblk(part("/dev/sda", kind="disk", children=[
    part("/dev/sda1", "vfat", mounts=["/boot/efi"]), part("/dev/sda2", "ext4", mounts=["/"])]))
lay = E.layout(PLAIN)
check("not encrypted", not lay["encrypted"] and not lay["boot_encrypted"] and not lay["volumes"], str(lay))
check("lsblk output unreadable: not encrypted", E.layout("not json")["encrypted"] is False)
check("old lsblk (mountpoint, one value)",
      E.layout(json.dumps({"blockdevices": [{"path": "/dev/sda1", "type": "part",
                                              "fstype": "crypto_LUKS", "fsver": "1", "uuid": "x",
                                              "children": [{"path": "/dev/mapper/r", "type": "crypt",
                                                            "mountpoint": "/"}]}]}))["encrypted"])

# ---------------------------------------------------------------- installer step
FSTAB = ("UUID=b007 /boot ext4 defaults 0 2\nUUID=AB-CD /boot/efi vfat umask=0077 0 2\n"
         "/dev/mapper/luks-aaa / ext4 defaults,noatime 0 1\n/dev/mapper/luks-bbb swap swap defaults 0 0\n")
new, kind = E.installed_target_plan(CRYPTTAB, FSTAB)
check("separate /boot: one password", kind == "password", kind)
check("separate /boot: crypttab", new == (
    "# written by the installer\n"
    "luks-aaa UUID=aaa zetarays luks,keyscript=decrypt_keyctl\n"
    "luks-bbb UUID=bbb zetarays luks,keyscript=decrypt_keyctl,initramfs\n"), repr(new))
check("installer step run twice: no second change", E.installed_target_plan(new, FSTAB) == (None, "password"))
new, kind = E.installed_target_plan(
    "luks-aaa UUID=aaa /crypto_keyfile.bin luks\nluks-bbb UUID=bbb /crypto_keyfile.bin luks\n", FSTAB)
check("/boot encrypted: key file kept, KEYFILE_PATTERN needed", (new, kind) == (None, "keyfile"))
check("root only, no swap: nothing to share",
      E.installed_target_plan("luks-aaa UUID=aaa none\n", FSTAB) == (None, "password"))
check("not encrypted: nothing", E.installed_target_plan("", FSTAB) == (None, None))
new, _k = E.installed_target_plan(CRYPTTAB + "data UUID=eee none luks\n", FSTAB)
check("a volume not in fstab is left alone", new.endswith("data UUID=eee none luks\n"), repr(new))
new, _k = E.installed_target_plan("luks-aaa UUID=aaa none luks,discard\nluks-bbb UUID=bbb none plain\n",
                                  FSTAB)
check("options kept, type not doubled",
      "luks,discard,keyscript=decrypt_keyctl\n" in new and " plain,keyscript=decrypt_keyctl,initramfs" in new,
      repr(new))
new, _k = E.installed_target_plan("luks-aaa UUID=aaa none luks\n"
                                  "luks-bbb UUID=bbb none luks,discard,keyscript=/bin/cat\n", FSTAB)
check("the swap's keyscript=/bin/cat replaced, not doubled (VM-A, lite 4 GB Erase + Encrypt)",
      "luks-bbb UUID=bbb zetarays luks,discard,keyscript=decrypt_keyctl,initramfs\n" in new, repr(new))

HOOK = '# comment\n#KEYFILE_PATTERN=\n#UMASK=0077\n'
text = E.with_setting(HOOK, "KEYFILE_PATTERN", "/crypto_keyfile.bin")
check("KEYFILE_PATTERN set once", text.count("KEYFILE_PATTERN") == 1
      and 'KEYFILE_PATTERN="/crypto_keyfile.bin"' in text and "#UMASK=0077" in text, repr(text))
check("KEYFILE_PATTERN idempotent", E.with_setting(text, "KEYFILE_PATTERN", "/crypto_keyfile.bin") == text)

# ---------------------------------------------------------------- headers
LUKS1 = """LUKS header information for /dev/sda3

Version:       \t1
Cipher name:   \taes
MK salt:       \t11 22 33 44 55 66 77 88 99 00 aa bb cc dd ee ff
               \t11 22 33 44 55 66 77 88 99 00 aa bb cc dd ee ff
UUID:          \taaa

Key Slot 0: ENABLED
\tIterations:         \t1932100
\tSalt:               \t5a 1c 0e 7d 2f 9b 44 01 6c 3e 88 aa 10 20 30 40
\t                      \t01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f 10
\tKey material offset:\t8
Key Slot 1: DISABLED
Key Slot 2: ENABLED
\tIterations:         \t1000
\tSalt:               \tde ad be ef 00 00 00 00 00 00 00 00 00 00 00 01
Key Slot 3: DISABLED
"""
d = E.parse_luks_dump(LUKS1)
check("LUKS1 version", d["version"] == "1", str(d))
check("LUKS1 active slots and salts", d["slots"] == {0: "5a1c0e7d2f9b44016c3e88aa10203040",
                                                     2: "deadbeef000000000000000000000001"}, str(d))

LUKS2 = """LUKS header information
Version:       \t2
Epoch:         \t5
Keyslots area: \t16744448 [bytes]
UUID:          \tddd
Flags:       \t(no flags)

Data segments:
  0: crypt
\toffset: 16777216 [bytes]
Keyslots:
  0: luks2
\tKey:        512 bits
\tPBKDF:      argon2id
\tSalt:       0a 0b 0c 0d 0e 0f 10 11 12 13 14 15 16 17 18 19
\t            1a 1b 1c 1d 1e 1f 20 21 22 23 24 25 26 27 28 29
  1: luks2
\tPBKDF:      pbkdf2
\tSalt:       ff ee dd cc bb aa 99 88 77 66 55 44 33 22 11 00
Tokens:
  0: clevis
\tKeyslot:    1
Digests:
  0: pbkdf2
\tSalt:       99 99 99 99 99 99 99 99 99 99 99 99 99 99 99 99
"""
d = E.parse_luks_dump(LUKS2)
check("LUKS2 version, slots, digest salt ignored",
      d["version"] == "2" and d["slots"] == {0: "0a0b0c0d0e0f10111213141516171819",
                                              1: "ffeeddccbbaa99887766554433221100"}, str(d))
check("LUKS2 tokens", d["tokens"] == {0: "clevis"}, str(d))
check("clevis list", E.parse_clevis_list(
    '1: tpm2 \'{"hash":"sha256","key":"ecc","pcr_bank":"sha256","pcr_ids":"7"}\'\n'
    "3: tang '{\"url\":\"http://x\"}'\n") == {1: "tpm2", 3: "tang"})
check("clevis list: nothing bound", E.parse_clevis_list("") == {})

state = {"made": "2026-12-17", "slots": {"aaa": {"slot": 2, "salt": "deadbeef000000000000000000000001"}}}
check("recovery key present", E.recovery_present(state, {"aaa": E.parse_luks_dump(LUKS1)}))
other = E.parse_luks_dump(LUKS1.replace("de ad be ef", "00 11 22 33"))
check("slot reused by another key: not the recovery key", not E.recovery_present(state, {"aaa": other}))
check("no state: no recovery key", not E.recovery_present({}, {"aaa": E.parse_luks_dump(LUKS1)}))

sysfs = os.path.join(TMP, "tpm")
os.makedirs(os.path.join(sysfs, "tpm0"))
check("no chip file: no TPM", not E.tpm_chip(sysfs))
with open(os.path.join(sysfs, "tpm0", "tpm_version_major"), "w") as f:
    f.write("1\n")
check("TPM 1.2 does not count", not E.tpm_chip(sysfs))
with open(os.path.join(sysfs, "tpm0", "tpm_version_major"), "w") as f:
    f.write("2\n")
check("TPM 2.0", E.tpm_chip(sysfs))

# ---------------------------------------------------------------- commands
digits = iter([7, 123456, 999999, 0, 42, 500000, 1, 654321])
key = E.new_recovery_key(lambda _n: next(digits))
check("recovery key format", key == "000007-123456-999999-000000-000042-500000-000001-654321", key)
check("recovery key random", re.fullmatch(r"(\d{6}-){7}\d{6}", E.new_recovery_key())
      and E.new_recovery_key() != E.new_recovery_key())
check("add key LUKS1", E.add_key_cmd("/dev/sda3", "1", "/run/k") ==
      ["cryptsetup", "luksAddKey", "--key-file=-", "--iter-time", "1000", "/dev/sda3", "/run/k"])
check("add key LUKS2: PBKDF2 for GRUB", E.add_key_cmd("/dev/sda3", "2", "/run/k")[5:7] == ["--pbkdf", "pbkdf2"])
check("kill slot", E.kill_slot_cmd("/dev/sda3", 2) == ["cryptsetup", "luksKillSlot", "--key-file=-",
                                                        "/dev/sda3", "2"])
check("test password", E.test_key_cmd("/dev/sda3") == ["cryptsetup", "open", "--test-passphrase",
                                                       "--key-file=-", "/dev/sda3"])
bind = E.clevis_bind_cmd("/dev/sda3")
check("clevis bind: password on stdin, PCR 7",
      bind[:9] == ["clevis", "luks", "bind", "-f", "-y", "-k", "-", "-d", "/dev/sda3"]
      and bind[9] == "tpm2" and json.loads(bind[10]) == {"pcr_bank": "sha256", "pcr_ids": "7"}, str(bind))
check("clevis unbind", E.clevis_unbind_cmd("/dev/sda3", 1) == ["clevis", "luks", "unbind", "-f", "-d",
                                                               "/dev/sda3", "-s", "1"])
try:
    E.kill_slot_cmd("/dev/sda3", "1; rm -rf /")
    check("slot must be a number", False)
except ValueError:
    check("slot must be a number", True)


# ---------------------------------------------------------------- the helper, fake cryptsetup
def load_helper():
    path = os.path.join(CHROOT, "usr", "libexec", "zeta-disk-encryption")
    loader = importlib.machinery.SourceFileLoader("zeta_disk_encryption", path)
    spec = importlib.util.spec_from_loader("zeta_disk_encryption", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


H = load_helper()
H.LOG = os.path.join(TMP, "log")
H.KEY_DIR = TMP
E.STATE = os.path.join(TMP, "state", "disk-encryption.json")
PASSWORD = "S3cret@Word-Ü"


class FakeDisk:
    """Key slots of two LUKS1 volumes; a slot holds its key and a salt."""

    def __init__(self):
        self.slots = {dev: {0: (PASSWORD, "%032x" % 999)} for dev in ("/dev/sda3", "/dev/sda4")}
        self.salt = 0
        self.commands = []
        self.fail_add_on = None

    def dump(self, dev):
        lines = ["Version:       \t1"]
        for n in range(8):
            if n in self.slots[dev]:
                lines += ["Key Slot %d: ENABLED" % n, "\tSalt:               \t%s" % self.slots[dev][n][1]]
            else:
                lines.append("Key Slot %d: DISABLED" % n)
        return "\n".join(lines)

    def opens(self, dev, secret):
        return any(k[0] == secret for k in self.slots[dev].values())

    def run(self, cmd, secret=None, timeout=180, check=True):
        self.commands.append(list(cmd))
        text = secret.decode() if secret is not None else None
        if cmd[:2] == ["cryptsetup", "luksDump"]:
            return self.dump(cmd[2])
        if cmd[:2] == ["cryptsetup", "luksAddKey"]:
            dev, keyfile = cmd[-2], cmd[-1]
            if dev == self.fail_add_on or not self.opens(dev, text):
                raise H.Failed("command")
            with open(keyfile) as f:
                new = f.read()
            free = min(n for n in range(8) if n not in self.slots[dev])
            self.salt += 1
            self.slots[dev][free] = (new, "%032x" % self.salt)
            return ""
        if cmd[:2] == ["cryptsetup", "luksKillSlot"]:
            if not self.opens(cmd[3], text):
                raise H.Failed("command")
            del self.slots[cmd[3]][int(cmd[4])]
            return ""
        raise AssertionError(cmd)


def fake_world(disk):
    H.run = disk.run
    H.system_layout = lambda: E.layout(AUTOMATIC, CRYPTTAB)

    def subprocess_run(cmd, input=None, **_kw):
        return types.SimpleNamespace(returncode=0 if disk.opens(cmd[-1], input.decode()) else 2)
    H.subprocess = types.SimpleNamespace(run=subprocess_run, SubprocessError=Exception)


def with_stdin(text, fn):
    old = sys.stdin
    sys.stdin = types.SimpleNamespace(buffer=types.SimpleNamespace(read=lambda n: text.encode()[:n]))
    try:
        return fn()
    finally:
        sys.stdin = old


disk = FakeDisk()
fake_world(disk)
out = with_stdin(PASSWORD, H.recovery_key)
first = out["key"]
check("recovery key: added to the root and the swap",
      all(any(k[0] == first for k in disk.slots[d].values()) for d in disk.slots), str(disk.slots))
check("recovery key: temporary key file wiped", not [n for n in os.listdir(TMP) if n.startswith("zeta-recovery-")])
check("recovery key: the password is never on a command line",
      not any(PASSWORD in " ".join(c) or first in " ".join(c) for c in disk.commands))
with open(E.STATE) as f:
    saved = json.load(f)
check("recovery key: state names slot and salt, never the key",
      set(saved["slots"]) == {"aaa", "bbb"} and first not in json.dumps(saved), str(saved))
check("status sees it", E.recovery_present(saved, {"aaa": H.dump({"device": "/dev/sda3"}),
                                                   "bbb": H.dump({"device": "/dev/sda4"})}))

second = with_stdin(PASSWORD, H.recovery_key)["key"]
check("a new recovery key replaces the old one",
      all(not any(k[0] == first for k in disk.slots[d].values())
          and any(k[0] == second for k in disk.slots[d].values()) for d in disk.slots), str(disk.slots))

try:
    with_stdin("wrong", H.recovery_key)
    check("wrong password refused", False)
except H.Failed as e:
    check("wrong password refused", e.code == "password", e.code)

disk.fail_add_on = "/dev/sda4"
before = {d: dict(s) for d, s in disk.slots.items()}
try:
    with_stdin(PASSWORD, H.recovery_key)
    check("failure on the swap: undone on the root", False)
except H.Failed:
    check("failure on the swap: undone on the root", disk.slots == before, str(disk.slots))
disk.fail_add_on = None

try:
    with_stdin("", H.recovery_key)
    check("empty password refused", False)
except H.Failed as e:
    check("empty password refused", e.code == "password")

H.system_layout = lambda: E.layout(PLAIN)
try:
    H.tpm_on()
    check("not encrypted: tpm-on refused", False)
except H.Failed as e:
    check("not encrypted: tpm-on refused", e.code == "not-encrypted", e.code)
H.system_layout = lambda: E.layout(MANUAL)
try:
    H.tpm_on()
    check("/boot encrypted: chip refused (GRUB asks first)", False)
except H.Failed as e:
    check("/boot encrypted: chip refused (GRUB asks first)", e.code == "boot", e.code)



# ---------------------------------------------------------------- installer step, fake target
def load_script(*parts):
    path = os.path.join(CHROOT, *parts)
    loader = importlib.machinery.SourceFileLoader(os.path.basename(path).replace("-", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def target(crypttab, keyctl=True):
    root = tempfile.mkdtemp(dir=TMP)
    T.CRYPTTAB, T.FSTAB = os.path.join(root, "crypttab"), os.path.join(root, "fstab")
    T.CONF_HOOK = os.path.join(root, "cryptsetup-initramfs", "conf-hook")
    T.KEYMAP_CONF = os.path.join(root, "zeta-keymap")
    T.DECRYPT_KEYCTL = os.path.join(root, "decrypt_keyctl")
    for path, text in ((T.CRYPTTAB, crypttab), (T.FSTAB, FSTAB), (T.DECRYPT_KEYCTL, "")):
        with open(path, "w") as f:
            f.write(text)
    T.shutil = types.SimpleNamespace(which=lambda _n: "/usr/bin/keyctl" if keyctl else None)
    code = T.main()
    return code, T.read(T.CRYPTTAB), T.read(T.CONF_HOOK), T.read(T.KEYMAP_CONF)


T = load_script("usr", "local", "libexec", "zeta-crypt-target")
code, tab, hook, keymap = target(CRYPTTAB)
check("target, separate /boot: shared prompt and keymap",
      code == 0 and "zetarays luks,keyscript=decrypt_keyctl,initramfs" in tab and keymap == "KEYMAP=y\n"
      and hook == "", repr((code, tab, hook, keymap)))
code, tab, _hook, keymap = target(CRYPTTAB, keyctl=False)
check("target without keyctl: crypttab untouched, keymap still set",
      code == 0 and tab == CRYPTTAB and keymap == "KEYMAP=y\n")
code, tab, hook, keymap = target("luks-aaa UUID=aaa /crypto_keyfile.bin luks\n")
check("target, /boot encrypted: KEYFILE_PATTERN for the key file",
      code == 0 and hook == 'KEYFILE_PATTERN="/crypto_keyfile.bin"\n' and keymap == "", repr((hook, keymap)))
code, tab, hook, keymap = target("")
check("target not encrypted: nothing written", code == 0 and hook == "" and keymap == "")

print("OK disk encryption: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
