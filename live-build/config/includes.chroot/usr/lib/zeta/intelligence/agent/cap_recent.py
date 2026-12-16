# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: «open my latest download».

  open_latest_download    the newest file in the Downloads folder (the XDG
                          download directory), opened with its default app

Files still being downloaded (.part, .crdownload...) and hidden files are
skipped. In guest mode the owner's downloads are not shown. understand()
holds the local rule; the words are language data (i18n-data/recent.json).
"""
from __future__ import annotations

import os
import re

from i18n import tr
from i18n_data import load

from .. import guest
from .capabilities import Outcome, capabilities, folder_of, open_file

_W = load("recent")
_LATEST = [re.compile(p) for p in _W["latest_download"]]
PARTIAL = (".part", ".crdownload", ".download", ".partial", ".tmp", ".opdownload")


def understand(t: str):
    """("open_latest_download", {}) for these sentences; None otherwise. `t`
    as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if t and any(rx.fullmatch(t) for rx in _LATEST):
        return "open_latest_download", {}
    return None


def newest_file(folder: str) -> str | None:
    """The most recently modified file of `folder` (not in subfolders), or None."""
    best, best_time = None, -1.0
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    for e in entries:
        if e.name.startswith(".") or e.name.lower().endswith(PARTIAL):
            continue
        try:
            if not e.is_file():
                continue
            mtime = e.stat().st_mtime
        except OSError:
            continue
        if mtime > best_time:
            best, best_time = e.path, mtime
    return best


def _check(args):
    if guest.active():
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


@capabilities("open_latest_download", "Opens the newest file in the Downloads folder.", {}, check=_check)
def open_latest_download(args):
    stop = _check(args)
    if stop:
        return stop
    folder = folder_of("downloads")
    if not folder or not os.path.isdir(folder):
        return Outcome(False, tr("I can't find your Downloads folder."))
    path = newest_file(folder)
    if not path:
        return Outcome(False, tr("There's no file in your Downloads folder."))
    return open_file({"item": path})
