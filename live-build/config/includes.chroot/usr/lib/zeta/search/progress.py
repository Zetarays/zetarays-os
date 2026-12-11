# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS search: the small state file of the first content index.

While the index of a user is built for the first time (or rebuilt with
`zeta-index --full`) the indexer writes how far it is to
~/.cache/zeta/index-state.json, at most once a second; the search panel
reads it to show one quiet line ("Reading your files: 1,240 of about
3,900") and ZETA reads it to say that the index is not ready yet.

    {"version": 1, "phase": "first", "running": true, "done": 1240,
     "total": 3900, "pid": 4711, "started": 1796640000.0, "updated": ...}

and when the first build is complete:

    {"version": 1, "phase": "first", "running": false, "complete": true,
     "done": 3900, "total": 3900, "finished": ...}

A run that was interrupted (logout, power loss) leaves "running": true with
a process that no longer exists: readers treat it as not running, and the
next run of the indexer sees an unfinished first build and goes on with it.

No GTK, no database, nothing heavy: json, os and time only (the panel
imports this module; reading the state is one small file read).
"""
from __future__ import annotations

import json
import os
import time

VERSION = 1
STATE = os.path.join(os.path.expanduser("~"), ".cache", "zeta", "index-state.json")
MIN_INTERVAL = 1.0               # seconds between two writes of the state file
STALE_SECONDS = 900.0            # no update for this long: the run is gone


def read(path: str | None = None) -> dict | None:
    """The state, or None when there is none (or it cannot be read)."""
    try:
        with open(path or STATE, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (ProcessLookupError, ValueError, TypeError, OverflowError):
        return False
    except OSError:
        return True                  # it exists, it is just not ours to signal
    return True


def building(state: dict | None, now: float | None = None, alive=_alive) -> bool:
    """True while a first build is really running: the state says so, its
    process exists and it was heard from recently."""
    if not state or not state.get("running"):
        return False
    now = time.time() if now is None else now
    try:
        updated = float(state.get("updated") or 0)
    except (TypeError, ValueError):
        return False
    if now - updated > STALE_SECONDS:
        return False
    return bool(alive(state.get("pid")))


def unfinished(state: dict | None) -> bool:
    """A first build was started and never completed (the next run of the
    indexer continues it and shows the progress again)."""
    return bool(state) and state.get("phase") == "first" and not state.get("complete")


def counts(state: dict | None):
    """(done, total) to show, total never smaller than done; None when the
    state has no usable numbers."""
    try:
        done = max(0, int(state.get("done")))
        total = max(0, int(state.get("total")))
    except (AttributeError, TypeError, ValueError):
        return None
    return done, max(done, total)


class Tracker:
    """The indexer's side: counts the files read and writes the state file,
    at most once every MIN_INTERVAL seconds (the first and the last state
    are always written)."""

    def __init__(self, total: int, path: str | None = None, interval: float | None = None,
                 clock=time.monotonic, wall=time.time):
        self.path = path or STATE
        self.total = max(0, int(total))
        self.done = 0
        self.interval = MIN_INTERVAL if interval is None else interval
        self.clock = clock
        self.wall = wall
        self.started = wall()
        self.writes = 0
        self._last = None
        self._write(running=True)

    def advance(self, n: int = 1):
        self.done += n
        if self._last is None or self.clock() - self._last >= self.interval:
            self._write(running=True)

    def finish(self):
        self._write(running=False, complete=True, finished=self.wall())

    def _write(self, **extra):
        state = {"version": VERSION, "phase": "first", "done": self.done,
                 "total": max(self.total, self.done), "pid": os.getpid(),
                 "started": self.started, "updated": self.wall()}
        state.update(extra)
        self._last = self.clock()
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        try:
            # written aside and renamed: a reader never sees half a file
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f)
            os.replace(tmp, self.path)
            self.writes += 1
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
