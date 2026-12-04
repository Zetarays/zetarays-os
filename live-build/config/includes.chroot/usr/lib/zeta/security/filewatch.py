# SPDX-License-Identifier: GPL-3.0-or-later
"""Event-driven file following for ZETA WATCH (no polling while idle).

    Watch(path)      wakes up when the file changes, is created, moved,
                     deleted or truncated (inotify on its directory)
    Follower(path)   the lines appended to a file, like "tail -F": it
                     follows rotation (file moved and recreated), truncation
                     and a file that does not exist yet

inotify is used through ctypes (glibc), so nothing new is needed in the
image. Where inotify is not available (another kernel, the watch limit
reached) Watch falls back to a check every `fallback` seconds, which is how
these files were read before.
"""
import ctypes
import errno
import os
import select
import struct
import time

IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ONLYDIR = 0x01000000
IN_NONBLOCK = os.O_NONBLOCK
IN_CLOEXEC = 0o2000000          # O_CLOEXEC on Linux (amd64 and arm64)

# the directory that holds the file: everything that can happen to the file
DIR_MASK = (IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE
            | IN_DELETE | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR)
# a parent, while the directory itself does not exist yet: only its creation
PARENT_MASK = IN_CREATE | IN_MOVED_TO | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR
_EVENT = struct.Struct("iIII")      # wd, mask, cookie, len (then the name)

_libc = None


def _inotify():
    """glibc's inotify functions, or None (not Linux, or no glibc)."""
    global _libc
    if _libc is None:
        try:
            lib = ctypes.CDLL(None, use_errno=True)
            lib.inotify_init1.argtypes = [ctypes.c_int]
            lib.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            lib.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
            _libc = lib
        except (OSError, AttributeError):
            _libc = False
    return _libc or None


def parse_events(data):
    """(wd, mask, name) of each event in a buffer read from an inotify fd."""
    events, pos = [], 0
    while pos + _EVENT.size <= len(data):
        wd, mask, _cookie, length = _EVENT.unpack_from(data, pos)
        pos += _EVENT.size
        name = data[pos:pos + length].split(b"\0", 1)[0].decode("utf-8", "surrogateescape")
        pos += length
        events.append((wd, mask, name))
    return events


class Watch:
    """Wakes up on changes to one file. wait() blocks without using the CPU."""

    def __init__(self, path, fallback=2.0, use_inotify=True):
        self.path = os.path.abspath(path)
        self.dir, self.name = os.path.split(self.path)
        self.fallback = fallback
        self.fd = None
        self.wd = None
        self.watched = None             # the directory watched now
        lib = _inotify() if use_inotify else None
        if lib is not None:
            fd = lib.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
            if fd >= 0:
                self.fd = fd
                self.lib = lib
                self._arm()

    @property
    def event_driven(self):
        return self.fd is not None and self.wd is not None

    def _target(self):
        """The file's directory, or its nearest parent that exists."""
        d = self.dir
        while d and not os.path.isdir(d):
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        return d

    def _arm(self):
        if self.fd is None:
            return
        target = self._target()
        if target == self.watched and self.wd is not None:
            return
        if self.wd is not None:
            self.lib.inotify_rm_watch(self.fd, self.wd)     # may already be gone: harmless
            self.wd = None
        mask = DIR_MASK if target == self.dir else PARENT_MASK
        wd = self.lib.inotify_add_watch(self.fd, os.fsencode(target), mask)
        if wd < 0:
            # no permission, or the watch limit reached: check every few seconds
            self.wd, self.watched = None, None
            return
        self.wd, self.watched = wd, target

    def _relevant(self, events):
        hit = False
        for wd, mask, name in events:
            if mask & IN_Q_OVERFLOW:
                hit = True              # events were lost: look again
            elif wd != self.wd:
                continue                # a watch replaced just before
            elif mask & (IN_IGNORED | IN_DELETE_SELF | IN_MOVE_SELF):
                self.wd, self.watched = None, None        # the directory itself went away
                hit = True
            elif self.watched != self.dir:
                hit = True              # a parent changed: maybe the directory now exists
            elif name == self.name:
                hit = True
        return hit

    def wait(self, timeout=None):
        """Returns True when the file may have changed, False after `timeout`
        seconds (None: wait as long as needed) without changes. Without
        inotify it returns after a short nap: callers always look again."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            self._arm()
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            if not self.event_driven:
                # no inotify: look again in a moment (callers always re-check)
                time.sleep(self.fallback if remaining is None else min(self.fallback, remaining))
                return True
            try:
                ready, _, _ = select.select([self.fd], [], [], remaining)
            except InterruptedError:
                continue
            if not ready:
                return False
            try:
                data = os.read(self.fd, 64 * 1024)
            except BlockingIOError:
                continue
            except OSError as e:
                if e.errno == errno.EINTR:
                    continue
                raise
            if self._relevant(parse_events(data)):
                self._arm()
                return True
            if deadline is not None and time.monotonic() >= deadline:
                return False

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = self.wd = self.watched = None


class Follower:
    """The lines appended to a file. Only whole lines are returned (a line
    still being written waits for its end), except the last line of a file
    that was rotated away, which is returned as it is."""

    CHUNK = 1024 * 1024

    def __init__(self, path, from_end=True, fallback=2.0, use_inotify=True):
        self.path = path
        # the watch starts before the first read: nothing written in between is missed
        self.watch = Watch(path, fallback=fallback, use_inotify=use_inotify)
        self.f = None
        self.ino = None
        self.partial = b""
        self._open(at_end=from_end)

    def _open(self, at_end):
        try:
            f = open(self.path, "rb")
        except OSError:
            return False
        self.f, self.ino, self.partial = f, os.fstat(f.fileno()).st_ino, b""
        if at_end:
            f.seek(0, os.SEEK_END)
        return True

    def _close(self):
        if self.f is not None:
            try:
                self.f.close()
            except OSError:
                pass
        self.f, self.ino, self.partial = None, None, b""

    def _drain(self, final=False):
        lines = []
        while True:
            try:
                chunk = self.f.read(self.CHUNK)
            except OSError:
                chunk = b""
            if not chunk:
                break
            data = self.partial + chunk
            end = data.rfind(b"\n") + 1
            lines.extend(data[:end].decode("utf-8", errors="replace").splitlines())
            self.partial = data[end:]
        if final and self.partial:
            lines.append(self.partial.decode("utf-8", errors="replace"))
            self.partial = b""
        return lines

    def read_available(self):
        """Every whole line written since the last call (never waits)."""
        lines = []
        if self.f is None:
            # missing at start, or rotated away: a new file is read from its start
            if not self._open(at_end=False):
                return lines
        lines += self._drain()
        try:
            st = os.stat(self.path)
        except OSError:
            st = None
        if st is None or st.st_ino != self.ino:
            # moved or deleted (rotation): finish the old file, then the new one
            lines += self._drain(final=True)
            self._close()
            if st is not None and self._open(at_end=False):
                lines += self._drain()
        elif st.st_size < self.f.tell():
            # truncated in place (copytruncate): start again from the top
            self.f.seek(0)
            self.partial = b""
            lines += self._drain()
        return lines

    def lines(self, timeout=None):
        """Waits until there are new lines and returns them; [] after
        `timeout` seconds without any (None: wait as long as needed)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            got = self.read_available()
            if got:
                return got
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return []
            self.watch.wait(remaining)

    def close(self):
        self._close()
        self.watch.close()
