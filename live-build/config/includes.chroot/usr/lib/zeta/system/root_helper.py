# SPDX-License-Identifier: GPL-3.0-or-later
"""The root helpers of /usr/libexec, both sides.

The helpers (zeta-gpu-driver, zeta-disk-encryption, zeta-brain-install)
share the error of a step, the JSON lines they print, one run at a time and
their log. Their callers (Settings pages, system/snapshots.py) share call(),
the one way to run a helper through pkexec and read its outcome.

A helper prints one JSON line per step and its result last; Settings reads
them through pkexec (ui/page_tools.pkexec_helper). When Settings closes
while a helper works, nobody reads those lines any more: emit() then stops
writing instead of failing, so a closed window never stops the work halfway.
"""
import fcntl
import json
import os
import subprocess
import sys
import threading
import time


class Failed(Exception):
    """A step failed: {"error": code, "detail": text, **extra} is the result."""

    def __init__(self, code, detail="", **extra):
        super().__init__(code)
        self.code, self.detail, self.extra = code, detail, extra

    def result(self, **more):
        return dict(self.extra, error=self.code, detail=self.detail, **more)


_reader_gone = False


def emit(**data):
    """One JSON line on stdout. False once nobody reads it any more (the
    caller went away): the lines after that are dropped, the work goes on."""
    global _reader_gone
    if _reader_gone:
        return False
    try:
        print(json.dumps(data), flush=True)
        return True
    except (OSError, ValueError):            # BrokenPipeError: the reader is gone
        _reader_gone = True
        _stdout_to_null()
        return False


def _stdout_to_null():
    """Python flushes stdout once more at exit: from now on it goes to
    /dev/null, so that flush cannot fail (or print a traceback) either."""
    try:
        fd = os.open(os.devnull, os.O_WRONLY)
        os.dup2(fd, sys.stdout.fileno())
        os.close(fd)
    except (OSError, ValueError):
        pass


LOCK_RETRY = 0.2                         # seconds between two tries of a waiting lock()


def lock(path, wait=0):
    """One run at a time: an open file with an exclusive lock (closing it
    lets go). The file is root's only (0600 in /run, where only root
    creates files), so no other account can open it and hold the lock to
    block a run; a file left readable by an older run is replaced first.
    Failed("busy") when another run holds it after wait seconds."""
    handle = _open_private(path)
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except OSError:
            if time.monotonic() >= deadline:
                handle.close()
                raise Failed("busy") from None
        time.sleep(LOCK_RETRY)


def _open_private(path):
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(path, flags, 0o600)
    if os.fstat(fd).st_mode & 0o077:
        # whoever opened it while it was readable could hold a lock on it
        os.close(fd)
        os.unlink(path)
        fd = os.open(path, flags | os.O_EXCL, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "w")


def lock_held(path, locks="/proc/locks"):
    """True while a run holds the lock of lock(path). Read from the
    kernel's list of locks: any account may ask, and asking never takes the
    lock, so it can't make the run's own attempt fail."""
    try:
        st = os.stat(path)
        with open(locks, encoding="ascii", errors="replace") as f:
            entries = f.read().splitlines()
    except OSError:
        return False
    wanted = "%02x:%02x:%d" % (os.major(st.st_dev), os.minor(st.st_dev), st.st_ino)
    for entry in entries:
        fields = entry.split()
        # "N: FLOCK ADVISORY WRITE pid maj:min:inode ..."; "N: -> ..." waits
        if len(fields) >= 6 and fields[1] == "FLOCK" and fields[5] == wanted:
            return True
    return False


def append_log(path, text, perms=0o600):
    """One entry at the end of a helper's log (a newline added if missing)."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(text.rstrip("\n") + "\n")
    os.chmod(path, perms)


# --- the caller's side (in a thread: it blocks until the helper ends) ---------------
def call(helper, *argv, timeout=900, on_line=None, secret=None, as_root=True, failed=None):
    """Run a /usr/libexec/zeta-* helper through pkexec.

    Returns (ok, outcome dict); outcome is None when the user closed the
    password window. The helpers print one JSON line, the outcome. A helper
    that takes long also prints its progress, one JSON line per step:
    on_line(dict) gets each line as it comes (in the same thread). secret
    (text, e.g. a disk password) goes to the helper's stdin, never to its
    command line; not together with on_line. as_root=False runs the helper
    as the user, for its commands that need no password (following a job).
    failed: the error text when the helper failed without saying why."""
    from i18n import language, tr
    cmd = (["pkexec"] if as_root else []) + [helper, "--lang=%s" % language()] + list(argv)
    try:
        if on_line is None:
            extra = {} if secret is None else {"input": secret}
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **extra)
            code, last = r.returncode, (r.stdout.strip().splitlines() or [""])[-1]
        else:
            code, last = _stream(cmd, timeout, on_line)
    except (OSError, subprocess.SubprocessError) as e:
        return False, {"error": str(e)}
    if code == 126:
        return False, None
    try:
        outcome = json.loads(last)
    except ValueError:
        outcome = {}
    if not isinstance(outcome, dict):
        outcome = {}
    if code == 127 and not last:
        return False, {"error": tr("The change needs an administrator's password, and it was not accepted.")}
    if code != 0 and not outcome.get("error"):
        outcome["error"] = failed or tr("Not changed.")
    return code == 0, outcome


def _stream(cmd, timeout, on_line):
    """Run cmd, giving each JSON line of its output to on_line as it comes:
    (exit code, the last line)."""
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, errors="replace")

    def stop():
        try:
            p.kill()
        except OSError:
            pass                                # pkexec already runs as root
    timer = threading.Timer(timeout, stop)
    timer.start()
    last = ""
    try:
        for line in p.stdout:
            if not line.strip():
                continue
            last = line.strip()
            try:
                data = json.loads(last)
            except ValueError:
                continue
            if isinstance(data, dict):
                on_line(data)
        return p.wait(), last
    finally:
        timer.cancel()
