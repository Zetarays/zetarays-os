# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: «open my latest download».

  open_latest_download    the newest file in the Downloads folder (the XDG
                          download directory), opened with its default app

Files still being downloaded and hidden files are skipped: the same rule
as the tidy (tidy.is_partial: «.part», «.crdownload», «.aria2», «.!ut»...
and the empty file a browser makes next to «name.part»). In guest mode the owner's downloads are not shown. understand()
holds the local rule; the words are language data (i18n-data/recent.json).
"""
from __future__ import annotations

import os
import re

from i18n import tr
from i18n_data import load

from .capabilities import Outcome, capabilities, folder_of, guest_check, open_file

_W = load("recent")
_LATEST = [re.compile(p) for p in _W["latest_download"]]


def understand(t: str):
    """("open_latest_download", {}) for these sentences; None otherwise. `t`
    as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if t and any(rx.fullmatch(t) for rx in _LATEST):
        return "open_latest_download", {}
    return None


def newest_file(folder: str) -> str | None:
    """The most recently modified file of `folder` (not in subfolders), or
    None; never a download that is not finished."""
    from ..tidy import is_partial
    best, best_time = None, -1.0
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    names = {e.name for e in entries}
    for e in entries:
        if e.name.startswith(".") or is_partial(e.name, names):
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


@capabilities("open_latest_download", "Opens the newest file in the Downloads folder.", {}, check=guest_check)
def open_latest_download(args):
    stop = guest_check(args)
    if stop:
        return stop
    folder = folder_of("downloads")
    if not folder or not os.path.isdir(folder):
        return Outcome(False, tr("I can't find your Downloads folder."))
    path = newest_file(folder)
    if not path:
        return Outcome(False, tr("There's no file in your Downloads folder."))
    return open_file({"item": path})
