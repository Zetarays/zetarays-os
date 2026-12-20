# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: «Reinstall ZETA RAYS keeping my files» from the internet (6.0).

Settings > Recovery checks which image is published for this computer
(SHA256SUMS, its signature and the size, a few hundred bytes); on the
person's click /usr/libexec/zeta-reinstall-image (root) downloads it into
/var/lib/zeta/recovery, checks its SHA-256 against SHA256SUMS, adds a
one-time GRUB entry that starts the image from the disk (live-boot's
findiso=) with the kernel word "zeta-reinstall", and makes it the next
start only (grub-reboot). The image opens zeta-reinstall at once, which
asks before changing anything; after a reinstall it removes the image.

The image is only as trustworthy as SHA256SUMS, so the list must carry a
detached signature (SHA256SUMS.gpg, made at release time by
tools/apt/sign-sums.py) that gpgv accepts against the key APT already trusts
for the ZETA RAYS updates (KEYRING, from the zeta-rays-release package). An
unsigned or wrongly signed list, or no keyring, and nothing is downloaded.
Every request stays on https, also across redirects (system/https_only.py).

What goes out: requests to download.zetarays.org for SHA256SUMS, its
signature, the size and the image, with the User-Agent of ZETA's web lookups
(websearch._user_agent(): the product and its version) and nothing else.
"""
import hashlib
import os
import platform
import re
import tempfile
import urllib.error
import urllib.request

BASE = "https://download.zetarays.org/releases"
STAGE_DIR = "/var/lib/zeta/recovery"
ENTRY_FILE = os.path.join(STAGE_DIR, "grub-entry.cfg")
ENTRY_ID = "zeta-reinstall"
ENTRY_TITLE = "Reinstall ZETA RAYS keeping my files"
CMDLINE_WORD = "zeta-reinstall"
SUMS_MAX = 64 * 1024
SIG_MAX = 16 * 1024
KEYRING = "/usr/share/keyrings/zeta-rays-archive-keyring.gpg"
GPGV = "/usr/bin/gpgv"
ISO_MAX = 16 * 1024 ** 3
TIMEOUT = 30
CHUNK = 1024 * 1024
SPACE_MARGIN = 2 * 1024 ** 3                  # left free on the disk after the download
NAME_RE = re.compile(r"^zetarays-[0-9][0-9.]*-(amd64|arm64)(-lite)?\.iso$")
ARCHES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def arch(machine=None):
    return ARCHES.get(machine or platform.machine(), "")


def iso_name(version, arch_name, lite=True):
    return "zetarays-%s-%s%s.iso" % (version, arch_name, "-lite" if lite else "")


def iso_url(version, arch_name, name):
    return "%s/%s/%s/iso/%s" % (BASE, version, arch_name, name)


def sums_url(version):
    return "%s/%s/SHA256SUMS" % (BASE, version)


def signature_url(version):
    return sums_url(version) + ".gpg"


class Unsigned(ValueError):
    """SHA256SUMS has no valid signature of the ZETA RAYS key."""


def parse_sums(text):
    """{file name: sha256} from a SHA256SUMS text ("HASH  NAME", "HASH *NAME",
    a path before the name is ignored)."""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(\S.*?)\s*$", line)
        if m:
            out[os.path.basename(m.group(2))] = m.group(1).lower()
    return out


def choose(sums, version, arch_name, lite=True):
    """(name, sha256) of the image to download: the lite one unless the full
    one is asked for or the lite one is not published. None when neither."""
    names = [iso_name(version, arch_name, lite), iso_name(version, arch_name, not lite)]
    for name in names:
        if name in sums:
            return name, sums[name]
    return None


def _user_agent():
    from intelligence.websearch import _user_agent as agent
    return agent()


def _open(url, method="GET"):
    from system.https_only import open_url
    req = urllib.request.Request(url, method=method, headers={"User-Agent": _user_agent()})
    return open_url(req, TIMEOUT)


def _fetch(url, limit):
    with _open(url) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("%s is too large" % url.rsplit("/", 1)[-1])
    return data


def signed(data, signature, keyring=None, gpgv=None):
    """True when `signature` is a valid detached signature of the bytes
    `data` by a key of `keyring` (default KEYRING; gpgv, with an empty home
    folder: no other key is trusted)."""
    from system import run
    keyring, gpgv = keyring or KEYRING, gpgv or GPGV
    if not data or not signature or not os.path.isfile(keyring):
        return False
    with tempfile.TemporaryDirectory(prefix="zeta-sums.") as folder:
        sig_path, data_path = os.path.join(folder, "SHA256SUMS.gpg"), os.path.join(folder, "SHA256SUMS")
        for path, blob in ((sig_path, signature), (data_path, data)):
            with open(path, "wb") as f:
                f.write(blob)
        out = run([gpgv, "--homedir", folder, "--status-fd", "1", "--keyring", keyring, sig_path, data_path],
                  timeout=30, check=True)
    return bool(out) and any(line.startswith("[GNUPG:] VALIDSIG ") for line in out.splitlines())


def fetch_sums(version):
    """The published SHA256SUMS of `version` as {name: sha256}, once its
    signature is checked; raises OSError (no network, not published) or
    ValueError (too large; Unsigned: no signature published next to it, or
    one that is not valid)."""
    data = _fetch(sums_url(version), SUMS_MAX)
    try:
        signature = _fetch(signature_url(version), SIG_MAX)
    except urllib.error.HTTPError as e:
        raise Unsigned("no signature for SHA256SUMS of %s (HTTP %s)" % (version, e.code)) from None
    if not signed(data, signature):
        raise Unsigned("SHA256SUMS of %s is not signed by the ZETA RAYS key" % version)
    return parse_sums(data.decode("utf-8", "replace"))


def remote_size(url):
    """The size the server announces for `url` (HEAD), None when unknown."""
    with _open(url, method="HEAD") as r:
        value = r.headers.get("Content-Length", "")
    return int(value) if value.isdigit() else None


def check(version=None, arch_name=None, lite=True):
    """What Settings shows before the download: {"name", "sha256", "size",
    "url"} or raises OSError/ValueError (no image published for it, or a
    server that does not say its size: the free space must be checked)."""
    from system.release import version as release_version
    version = version or release_version()
    arch_name = arch_name or arch()
    picked = choose(fetch_sums(version), version, arch_name, lite)
    if not picked:
        raise ValueError("no image for %s %s" % (version, arch_name))
    name, sha = picked
    url = iso_url(version, arch_name, name)
    size = remote_size(url)
    if not size:
        raise ValueError("the size of %s is unknown" % name)
    return {"name": name, "sha256": sha, "size": size, "url": url}


def download(url, dest, sha256, size, on_progress=None):
    """Download `url` to dest + ".partial", checking the size announced and
    the SHA-256 while it is written, then rename it to dest. Returns None,
    or the reason it failed (the partial file is removed)."""
    partial = dest + ".partial"
    digest, done = hashlib.sha256(), 0
    limit = min(size or ISO_MAX, ISO_MAX)
    try:
        with _open(url) as r, open(partial, "wb") as out:
            while True:
                block = r.read(CHUNK)
                if not block:
                    break
                done += len(block)
                if done > limit:
                    raise ValueError("larger than announced")
                digest.update(block)
                out.write(block)
                if on_progress and size:
                    on_progress(done / size)
            out.flush()
            os.fsync(out.fileno())
        if size and done != size:
            raise ValueError("incomplete: %d of %d bytes" % (done, size))
        if digest.hexdigest() != sha256:
            raise ValueError("SHA-256 does not match")
        os.replace(partial, dest)
        return None
    except (OSError, ValueError) as e:
        try:
            os.unlink(partial)
        except OSError:
            pass
        return str(e)


def space_ok(free_bytes, size, margin=SPACE_MARGIN):
    return free_bytes is not None and size is not None and free_bytes >= size + margin


def live_boot(grub_cfg):
    """(kernel, initrd, arguments) of the image's first boot entry ("Try ZETA
    RAYS OS"), read from its /boot/grub/grub.cfg; None when it is not the
    expected shape."""
    entry = re.search(r"^menuentry\b[^\n]*\{(.*?)^\}", grub_cfg or "", re.M | re.S)
    if not entry:
        return None
    body = entry.group(1)
    linux = re.search(r"^\s*linux\s+(/\S+)\s*(.*)$", body, re.M)
    initrd = re.search(r"^\s*initrd\s+(/\S+)\s*$", body, re.M)
    if not linux or not initrd or "boot=live" not in linux.group(2).split():
        return None
    args = [a for a in linux.group(2).split() if not a.startswith("findiso=") and a != CMDLINE_WORD]
    return linux.group(1), initrd.group(1), " ".join(args)


GRUB_SAFE = re.compile(r"^[A-Za-z0-9/._@+,=:-]+$")


def grub_entry(fs_uuid, modules, iso_path, kernel, initrd, args):
    """The GRUB menu entry that starts the downloaded image from the disk.

    fs_uuid: the filesystem holding the image (grub-probe --target=fs_uuid);
    modules: what GRUB needs to read it (grub-probe --target=fs and
    --target=abstraction, e.g. ["ext2"] or ["lvm", "btrfs"]); iso_path: the
    image's path inside that filesystem (grub-mkrelpath); kernel, initrd,
    args: from live_boot(). ValueError for anything that is not a plain
    name, so nothing can break out of the entry."""
    for value in [fs_uuid, iso_path, kernel, initrd] + list(modules) + args.split():
        if not GRUB_SAFE.match(value):
            raise ValueError("unexpected value for the GRUB entry: %r" % value)
    lines = ["menuentry '%s' --id %s --class zeta-reinstall {" % (ENTRY_TITLE, ENTRY_ID)]
    lines += ["\tinsmod %s" % m for m in ["part_gpt", "part_msdos"] + list(modules) + ["loopback", "iso9660"]]
    lines += ["\tsearch --no-floppy --fs-uuid --set=root %s" % fs_uuid,
              "\tloopback loop %s" % iso_path,
              "\tlinux (loop)%s %s findiso=%s %s" % (kernel, args, iso_path, CMDLINE_WORD),
              "\tinitrd (loop)%s" % initrd,
              "}"]
    return "\n".join(lines) + "\n"


def staged():
    """The image waiting for the next start: {"name", "size"} or None (Settings)."""
    if not os.path.isfile(ENTRY_FILE):
        return None
    try:
        names = sorted(n for n in os.listdir(STAGE_DIR) if NAME_RE.match(n))
    except OSError:
        return None
    if not names:
        return None
    path = os.path.join(STAGE_DIR, names[-1])
    return {"name": names[-1], "size": os.path.getsize(path)}
