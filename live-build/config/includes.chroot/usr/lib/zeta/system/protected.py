# SPDX-License-Identifier: GPL-3.0-or-later
"""The data folders nothing of ZETA RAYS may walk, watch or write.

/etc/zeta/protected-paths lists them, one absolute path per line (# starts a
comment): media and NAS shares, data disks. The indexer, photos, tidy,
repair, reminders, resume and Undo all read the list through here, so they
always agree on what is protected. A missing list protects nothing extra.

Each caller passes its own copy of the list's path (tests point it at a
temporary file).
"""
from __future__ import annotations

import os

LIST = "/etc/zeta/protected-paths"


def entries(listing: str | None = None) -> list[str]:
    """The absolute paths written in the list, as written (normalized, not
    resolved): for a list read from another system's disk, whose links
    only mean something inside that system."""
    out = []
    try:
        with open(listing or LIST, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line.startswith("/"):
                    out.append("/" + os.path.normpath(line).lstrip("/"))
    except OSError:
        pass
    return out


def roots(listing: str | None = None) -> list[str]:
    """The real paths in the list, without a trailing slash ("/" stays "/")."""
    return [os.path.realpath(p).rstrip("/") or "/" for p in entries(listing)]


def inside(path: str, folders) -> bool:
    """Is `path` one of the folders or inside one (real paths compared)?"""
    real = os.path.realpath(path)
    for f in folders:
        f = os.path.realpath(f).rstrip("/") or "/"
        if real == f or real.startswith(f.rstrip("/") + "/"):
            return True
    return False


def protected(path: str, listing: str | None = None) -> bool:
    """Is `path` inside a protected folder?"""
    return inside(path, roots(listing))
