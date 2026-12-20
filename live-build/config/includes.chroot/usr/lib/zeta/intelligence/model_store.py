# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the pinned AI models and Ollama's model store (6.0).

The models ZETA RAYS ships are pinned: their Ollama manifests live in
/usr/share/zeta/ai-models/<name>/<tag> (in the repository under
includes.chroot), and every file of a model must match the SHA-256 digest
written there. One implementation, used in three places:

  - the build (tools/download-ai-model.sh, tools/download-embedding-model.sh)
    fills the image's store from the official Ollama registry: `fetch`;
  - a lite image leaves the chat models out (build.sh): `exclusive`;
  - at the first start of a lite system ZETA downloads them for one user
    (intelligence/brain.py: download_blob, resumable with HTTP ranges) and
    the root helper /usr/libexec/zeta-brain-install copies them into the
    store, checking every byte it writes (install_blob).

Standard library and system.atomic_file only, no translations: the build
computer runs it too.

    python3 -m intelligence.model_store fetch [--store DIR] [--local DIR] MODEL...
    python3 -m intelligence.model_store exclusive MODEL... [--keep MODEL...]
"""
from __future__ import annotations

import errno
import hashlib
import http.client
import json
import os
import re
import stat
import sys
import time
import urllib.error
import urllib.request

from system import atomic_file
from system.https_only import open_url

from .engines import MODELS_DIR

PINS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..",
                    "share", "zeta", "ai-models")
STORE = MODELS_DIR
REGISTRY = "https://registry.ollama.ai/v2/library"
MANIFESTS = os.path.join("manifests", "registry.ollama.ai", "library")
CHUNK = 1024 * 1024
TIMEOUT = 30                 # seconds without a byte before a connection counts as lost
RETRIES = 3                  # a connection lost halfway: resumed this many times
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
USAGE = ("usage: model_store fetch [--store DIR] [--local DIR] MODEL...\n"
         "       model_store exclusive MODEL... [--keep MODEL...]   (default: every other pinned model)")


class StoreError(Exception):
    """A model can't be fetched or installed. kind: "pin" (no valid pinned
    manifest), "offline" (no connection to the registry), "http" (the
    registry refused), "size" (more data than pinned), "digest" (the file
    does not match its SHA-256), "disk" (no room or no write access),
    "staged" (the downloaded file is not a plain file of the pinned size)."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__("%s: %s" % (kind, detail) if detail else kind)
        self.kind, self.detail = kind, detail


# --- names and pinned manifests ------------------------------------------------

def split(model: str) -> tuple[str, str]:
    """"qwen3:4b-instruct" -> ("qwen3", "4b-instruct"); StoreError("pin") for
    anything that is not a plain library name (no path can be smuggled in)."""
    name, _, tag = (model or "").partition(":")
    if not (_NAME.fullmatch(name) and _NAME.fullmatch(tag)) or ".." in model:
        raise StoreError("pin", model)
    return name, tag


def pinned(pins: str = PINS) -> list[str]:
    """The models with a pinned manifest, sorted."""
    out = []
    try:
        names = os.listdir(pins)
    except OSError:
        return out
    for name in names:
        folder = os.path.join(pins, name)
        if _NAME.fullmatch(name) and os.path.isdir(folder):
            out += ["%s:%s" % (name, tag) for tag in os.listdir(folder) if _NAME.fullmatch(tag)]
    return sorted(out)


def pin_path(model: str, pins: str = PINS) -> str:
    name, tag = split(model)
    return os.path.join(pins, name, tag)


def load_pin(model: str, pins: str = PINS) -> dict:
    """The pinned manifest of `model`, checked: a config and layers, each
    with a sha256 digest and a positive size. StoreError("pin") otherwise."""
    try:
        with open(pin_path(model, pins), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise StoreError("pin", "%s (%s)" % (model, e)) from None
    entries = [data.get("config")] + list(data.get("layers") or []) if isinstance(data, dict) else []
    if len(entries) < 2 or not all(_valid_entry(e) for e in entries):
        raise StoreError("pin", model)
    return data


def _valid_entry(entry) -> bool:
    return (isinstance(entry, dict) and isinstance(entry.get("digest"), str)
            and _DIGEST.fullmatch(entry["digest"]) is not None
            and isinstance(entry.get("size"), int) and entry["size"] > 0)


def blobs(manifest: dict) -> list[tuple[str, int]]:
    """[(digest, size)] of a checked manifest: the config, then the layers."""
    return [(e["digest"], e["size"]) for e in [manifest["config"]] + manifest["layers"]]


def total_size(manifest: dict) -> int:
    return sum(size for _d, size in blobs(manifest))


def blob_name(digest: str) -> str:
    """Ollama's file name of a blob: "sha256-<hex>"."""
    return digest.replace(":", "-")


def blob_path(store: str, digest: str) -> str:
    return os.path.join(store, "blobs", blob_name(digest))


def manifest_path(store: str, model: str) -> str:
    name, tag = split(model)
    return os.path.join(store, MANIFESTS, name, tag)


# --- what is in a store --------------------------------------------------------

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def has_blob(path: str, size: int) -> bool:
    """A file of the expected size is there (no hashing: cheap)."""
    try:
        return os.path.getsize(path) == size
    except OSError:
        return False


def verified(path: str, digest: str, size: int) -> bool:
    """The file is there, of the pinned size and with the pinned digest."""
    try:
        return has_blob(path, size) and sha256_file(path) == digest
    except OSError:
        return False


def installed(model: str, store: str = STORE, pins: str = PINS) -> bool:
    """The model's manifest is in the store and every file has its size."""
    manifest = load_pin(model, pins)
    return os.path.isfile(manifest_path(store, model)) and all(
        has_blob(blob_path(store, d), size) for d, size in blobs(manifest))


def exclusive(drop, keep=None, pins: str = PINS) -> list[str]:
    """The store files (relative paths) that belong to the models `drop` and
    to none of the models `keep` (by default every other pinned model): their
    manifests and the blobs only they use. A lite image leaves exactly these
    out."""
    if keep is None:
        keep = [model for model in pinned(pins) if model not in drop]
    kept = {d for model in keep for d, _s in blobs(load_pin(model, pins))}
    out = []
    for model in drop:
        name, tag = split(model)
        out.append(os.path.join(MANIFESTS, name, tag))
        out += [os.path.join("blobs", blob_name(d)) for d, _s in blobs(load_pin(model, pins))
                if d not in kept]
    return sorted(set(out))


# --- downloading one file -------------------------------------------------------

def blob_url(model: str, digest: str, registry: str = REGISTRY) -> str:
    return "%s/%s/blobs/%s" % (registry, split(model)[0], digest)


def _network_kind(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return "http"
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EACCES, errno.EROFS):
        return "disk"
    return "offline"


def _open(url: str, offset: int, user_agent: str):
    headers = {"User-Agent": user_agent}
    if offset:
        headers["Range"] = "bytes=%d-" % offset
    return open_url(urllib.request.Request(url, headers=headers), TIMEOUT)


def _start_of(response) -> int:
    """Where the data of a 206 answer starts (Content-Range "bytes 10-99/100")."""
    m = re.match(r"bytes (\d+)-", response.headers.get("Content-Range", ""))
    return int(m.group(1)) if m else -1


def download_blob(url: str, partial: str, digest: str, size: int, user_agent: str,
                  progress=None, should_stop=None) -> bool:
    """Download one pinned file into `partial`, going on from what is already
    there (HTTP Range), and check it. True when `partial` is complete and
    verified; False when should_stop() asked to stop (the part stays for
    next time). progress(bytes in the file) after every chunk. Never writes
    more than `size` bytes; StoreError on any failure (a damaged file is
    deleted, a part cut by the network is kept)."""
    lost = 0
    while True:
        try:
            offset = os.path.getsize(partial)
        except OSError:
            offset = 0
        if offset > size:
            os.unlink(partial)
            offset = 0
        if offset == size:
            break
        try:
            if _receive(url, partial, offset, size, user_agent, progress, should_stop):
                return False
        except urllib.error.HTTPError as e:
            if e.code == 416 and offset:            # the range is past the end: start over
                os.unlink(partial)
                continue
            raise StoreError("http", "%s %s" % (e.code, url)) from None
        except (OSError, http.client.HTTPException) as e:  # URLError, timeouts, cut transfers
            kind = _network_kind(e)
            try:
                grew = os.path.getsize(partial) > offset
            except OSError:
                grew = False
            if kind != "offline" or not grew or lost >= RETRIES:
                raise StoreError(kind, str(e)) from None
            lost += 1
            time.sleep(min(2 * lost, 5))
    if sha256_file(partial) != digest:
        os.unlink(partial)
        raise StoreError("digest", digest)
    return True


def _receive(url, partial, offset, size, user_agent, progress, should_stop) -> bool:
    """One request; True when stopped on request."""
    with _open(url, offset, user_agent) as r:
        if r.status == 206 and _start_of(r) != offset:
            raise StoreError("http", "wrong range from %s" % url)
        if r.status == 200 and offset:
            offset = 0                               # the server ignored the range
        with open(partial, "r+b" if offset else "wb") as f:
            f.seek(offset)
            f.truncate()
            while offset < size:
                if should_stop and should_stop():
                    return True
                chunk = r.read(min(CHUNK, size - offset))
                if not chunk:
                    break
                f.write(chunk)
                offset += len(chunk)
                if progress:
                    progress(offset)
            if offset == size and r.read(1):
                raise StoreError("size", url)
    if offset < size:
        raise ConnectionError("the connection closed at %d of %d bytes" % (offset, size))
    return False


# --- writing into the store -----------------------------------------------------

def install_blob(source: str, store: str, digest: str, size: int, owner=None) -> None:
    """Copy a downloaded file into the store, hashing exactly the bytes
    written: the copy takes its name only when they match the pinned digest,
    so a file changed while it is read can't get in. The source must be a
    plain file (no link, no pipe) of the pinned size. owner: (uid, gid) of
    the new file. StoreError on failure."""
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as e:
        raise StoreError("staged", "%s (%s)" % (source, e.strerror)) from None
    with os.fdopen(fd, "rb") as src:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size != size:
            raise StoreError("staged", source)
        dest = blob_path(store, digest)
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with atomic_file(dest, 0o644, binary=True) as out:
                h, copied = hashlib.sha256(), 0
                for chunk in iter(lambda: src.read(CHUNK), b""):
                    copied += len(chunk)
                    if copied > size:
                        raise StoreError("staged", source)
                    h.update(chunk)
                    out.write(chunk)
                if "sha256:" + h.hexdigest() != digest:
                    raise StoreError("digest", digest)
        except OSError as e:
            raise StoreError("disk", str(e)) from None
    if owner:
        os.chown(dest, *owner)


def write_manifest(model: str, store: str = STORE, pins: str = PINS, owner=None) -> None:
    """Put the pinned manifest in the store (last, once every blob is there:
    Ollama never sees a model with missing files)."""
    path = manifest_path(store, model)
    with open(pin_path(model, pins), "rb") as f:
        data = f.read()
    folder = os.path.dirname(path)
    made = []
    while not os.path.isdir(folder):
        made.append(folder)
        folder = os.path.dirname(folder)
    for folder in reversed(made):
        os.mkdir(folder, 0o755)
        if owner:
            os.chown(folder, *owner)
    with atomic_file(path, 0o644, binary=True) as f:
        f.write(data)
    if owner:
        os.chown(path, *owner)


# --- the build ----------------------------------------------------------------

def fetch(model: str, store: str, local: str = "", user_agent: str = "zetarays-build",
          registry: str = REGISTRY, pins: str = PINS, say=print) -> None:
    """Fill `store` with a pinned model: every file already verified there is
    kept, a verified copy in the store `local` is linked (or copied), the
    rest is downloaded; then the manifest. StoreError on failure."""
    manifest = load_pin(model, pins)
    for digest, size in blobs(manifest):
        dest = blob_path(store, digest)
        if verified(dest, digest, size):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        mine = blob_path(local, digest) if local else ""
        if mine and verified(mine, digest, size):
            if os.path.lexists(dest):
                os.unlink(dest)
            try:
                os.link(mine, dest)
            except OSError:
                install_blob(mine, store, digest, size)
            continue
        say("downloading %s %s…" % (model, digest[:19]))
        download_blob(blob_url(model, digest, registry), dest + ".partial", digest, size, user_agent)
        os.replace(dest + ".partial", dest)
    write_manifest(model, store, pins)


def main(argv) -> int:
    args, opts = [], {"--store": STORE, "--local": ""}
    keep, it = None, iter(argv)
    for a in it:
        if a in opts:
            opts[a] = next(it, "")
        elif a == "--keep":
            keep = list(it)
        else:
            args.append(a)
    if len(args) < 2 or args[0] not in ("fetch", "exclusive"):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if args[0] == "exclusive":
            print("\n".join(exclusive(args[1:], keep)))
            return 0
        for model in args[1:]:
            fetch(model, opts["--store"], opts["--local"])
            print("AI model %s ready (digests verified)" % model)
    except (StoreError, OSError) as e:
        print("model store: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
