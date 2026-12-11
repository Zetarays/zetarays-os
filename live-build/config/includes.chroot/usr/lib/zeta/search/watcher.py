# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS search: near real-time index updates (zeta-index --watch).

Started by the hourly indexing service (zeta-index.service starts
zeta-index-watch.service, which has ConditionACPower=true) and only while
the computer is on AC power. inotifywait (inotify-tools) watches the
indexed folders; this process sleeps on its output, so it costs no CPU
while nothing changes. Changed paths are collected for DEBOUNCE seconds
after the first change, then only those paths are indexed again
(indexer.reindex_paths). On battery it stops at the next change: the
hourly pass catches up later.

The same exclusions as the full pass apply: hidden folders, caches, .git,
node_modules, the user's exclusion list, the protected paths of the
computer (/etc/zeta/protected-paths) and .noindex folders are not even
watched (inotifywait gets them as "@path" exclusions), and every event is
checked again before indexing.
"""
from __future__ import annotations

import os
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

from . import indexer as I

DEBOUNCE = 30.0                  # seconds from the first change to the update
MAX_PENDING = 5000               # more than this: one incremental pass instead
MAX_WATCHED_DIRS = 30000         # inotify watches: above this the watcher is not started
RETRY = 30.0                     # the hourly pass holds the index: try again later

EVENTS = "close_write,moved_to,moved_from,delete,create"


def parse_event(line: str):
    """(events, path) from an inotifywait line "%e<TAB>%w%f", or None."""
    events, sep, path = line.partition("\t")
    if not sep or not path:
        return None
    return frozenset(events.split(",")), path


def exclude_regex() -> str:
    """inotifywait --exclude: hidden and excluded folder names anywhere."""
    names = sorted(n for n in I.EXCLUDE_NAMES if not n.startswith("."))
    alternatives = ["\\.[^/]*"] + [I.Q.ere_escape(n) for n in names]
    return "(^|/)(%s)(/|$)" % "|".join(alternatives)


def watch_plan(exclusions=None):
    """(recursive roots, top-only roots, folders not to watch, number of
    watched folders) for the current indexed folders."""
    if exclusions is None:
        exclusions = I.load_exclusions()
    recursive, top, skip = [], [], []
    count = 0
    for root, top_only in I.roots():
        if I.excluded_by_user(root, exclusions):
            continue                    # excluded or protected as a whole: not even watched
        if top_only:
            top.append(root)
            count += 1
            continue
        recursive.append(root)
        stack = [(root, 0)]
        while stack:
            d, depth = stack.pop()
            count += 1
            try:
                with os.scandir(d) as it:
                    entries = list(it)
            except OSError:
                continue
            if any(e.name == I.NOINDEX for e in entries) and d != root:
                skip.append(d)
                continue
            for e in entries:
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if I.skip_dir_name(e.name) or I.excluded_by_user(e.path, exclusions) \
                        or depth + 1 > I.MAX_DEPTH:
                    skip.append(e.path)
                    continue
                stack.append((e.path, depth + 1))
    return recursive, top, skip, count


def _start(argv):
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL)


def run() -> int:
    if not shutil.which("inotifywait"):
        print("zeta-index --watch: inotifywait (inotify-tools) is not installed", file=sys.stderr)
        return 0
    if not I.on_ac_power():
        return 0
    recursive, top, skip, count = watch_plan()
    if count > MAX_WATCHED_DIRS:
        print("zeta-index --watch: %d folders, too many to watch; the hourly update stays"
              % count, file=sys.stderr)
        return 0
    procs = []
    listing = None
    fmt = ["--format", "%e\t%w%f", "-m", "-q", "-e", EVENTS]
    if recursive:
        # roots and "@excluded" folders through a file: no command line limit
        fd, listing = tempfile.mkstemp(prefix="zeta-watch-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            for r in recursive:
                f.write(r + "\n")
            for s in skip:
                f.write("@" + s + "\n")
        procs.append(_start(["inotifywait", "-r", "--exclude", exclude_regex(),
                             "--fromfile", listing] + fmt))
    if top:
        procs.append(_start(["inotifywait", "--exclude", exclude_regex()] + fmt + ["--"] + top))

    def stop(*_):
        for p in procs:
            if p.poll() is None:
                p.terminate()
        if listing:
            try:
                os.unlink(listing)
            except OSError:
                pass
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    buffers = {p.stdout.fileno(): b"" for p in procs}
    pending, overflow, deadline = set(), False, None
    try:
        while buffers:
            timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
            ready, _w, _x = select.select(list(buffers), [], [], timeout)
            for fd in ready:
                chunk = os.read(fd, 65536)
                if not chunk:                   # inotifywait ended (limit reached, folder gone)
                    del buffers[fd]
                    continue
                data = buffers[fd] + chunk
                lines = data.split(b"\n")
                buffers[fd] = lines.pop()
                for raw in lines:
                    ev = parse_event(raw.decode("utf-8", "surrogateescape"))
                    if ev is None:
                        continue
                    events, path = ev
                    if "Q_OVERFLOW" in events:
                        overflow = True
                    elif len(pending) < MAX_PENDING:
                        pending.add(path)
                    else:
                        overflow = True
                    if deadline is None:
                        deadline = time.monotonic() + DEBOUNCE
            if deadline is None or time.monotonic() < deadline:
                continue
            if not I.on_ac_power():
                break                           # on battery: the hourly pass catches up
            with I.run_lock(wait=False) as mine:
                if not mine:
                    deadline = time.monotonic() + RETRY
                    continue
                try:
                    if overflow:
                        I.reindex()
                    else:
                        I.reindex_paths(pending)
                except sqlite3.Error as e:
                    print("zeta-index --watch: %s" % e, file=sys.stderr)
                    deadline = time.monotonic() + RETRY
                    continue
            pending, overflow, deadline = set(), False, None
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        if listing:
            try:
                os.unlink(listing)
            except OSError:
                pass
    # every inotifywait ended (limit reached) or on battery: the timer stays
    return 0
