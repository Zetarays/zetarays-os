#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Signs a release's SHA256SUMS with the ZETA RAYS package signing key.

    tools/apt/sign-sums.py FILE...      writes FILE.gpg next to each FILE

Settings > Recovery («Reinstall ZETA RAYS keeping my files») downloads
releases/VERSION/SHA256SUMS and refuses it unless gpgv accepts
SHA256SUMS.gpg against the key APT already trusts for the ZETA RAYS updates
(/usr/share/keyrings/zeta-rays-archive-keyring.gpg, system/recovery_image.py).
Run at release time by tools/sync-site.sh. The private key is read where it
is kept (~/RAiX/.cache/v30/repo-key, or $ZETA_REPO_KEY_DIR) and never copied:
only the detached signature is written. Before writing, the key is checked
to be the one of the shipped keyring (tools/apt/zeta-rays-archive-keyring.gpg).
"""
import hashlib
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from openpgp import Key  # noqa: E402

KEY_DIR = os.environ.get("ZETA_REPO_KEY_DIR", os.path.join(ROOT, ".cache", "v30", "repo-key"))
KEYRING = os.path.join(HERE, "zeta-rays-archive-keyring.gpg")


def keyring_fingerprint(data):
    """The v4 fingerprint of the first packet of a binary keyring (its public key)."""
    if len(data) < 2 or data[0] & 0x80 == 0:
        raise ValueError("not an OpenPGP keyring")
    if data[0] & 0x40:                                       # new packet format
        tag, first = data[0] & 0x3F, data[1]
        if first < 192:
            start, length = 2, first
        elif first < 224:
            start, length = 3, ((first - 192) << 8) + data[2] + 192
        else:
            start, length = 6, struct.unpack(">I", data[2:6])[0]
    else:                                                    # old format
        tag, kind = (data[0] >> 2) & 0x0F, data[0] & 0x03
        size = {0: 1, 1: 2, 2: 4}.get(kind)
        if size is None:
            raise ValueError("indeterminate packet length")
        start, length = 1 + size, int.from_bytes(data[1:1 + size], "big")
    if tag != 6:
        raise ValueError("the keyring does not start with a public key")
    body = data[start:start + length]
    return hashlib.sha1(b"\x99" + struct.pack(">H", len(body)) + body).digest()


def load_key(key_dir=KEY_DIR, keyring=KEYRING):
    meta = json.load(open(os.path.join(key_dir, "key.json")))
    with open(os.path.join(key_dir, "private-ed25519.pem"), "rb") as f:
        key = Key(f.read(), meta["created"])
    with open(keyring, "rb") as f:
        shipped = keyring_fingerprint(f.read())
    if key.fingerprint != shipped:
        raise ValueError("the private key is not the one of %s" % keyring)
    return key


def sign(path, key, now=None):
    """Writes path + ".gpg" (armored detached signature); its path."""
    with open(path, "rb") as f:
        data = f.read()
    out = path + ".gpg"
    with open(out + ".partial", "w") as f:
        f.write(key.detached(data, int(now if now is not None else time.time())))
    os.replace(out + ".partial", out)
    return out


def main(paths):
    if not paths:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    key = load_key()
    for path in paths:
        print("signed: %s" % sign(path, key))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
