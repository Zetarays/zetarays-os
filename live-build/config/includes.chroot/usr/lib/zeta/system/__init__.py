# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — system access (audio, network, Bluetooth, power) for the ZETA RAYS apps.

Simple, stateless functions that call the standard tools
(wpctl, nmcli, busctl, systemctl, loginctl). They never raise:
if something is missing they return empty values and the UI adapts.
"""
import os
import signal
import subprocess


SBIN = ("/usr/sbin", "/sbin")


def tool(name):
    """The path of a system command, also when it lives in /usr/sbin.
    Debian leaves that folder out of ordinary users' PATH; the desktop
    session gets it from /etc/profile.d/zeta-path.sh, but a program started
    without that profile (a user service, ssh, a timer) did not find iw,
    rfkill, cupsenable or ldconfig (the hotspot answered "no access point"
    from such a shell, 9 Dec 2026). The bare name when it is nowhere."""
    import shutil
    found = shutil.which(name)
    if found:
        return found
    for folder in SBIN:
        path = os.path.join(folder, name)
        if os.access(path, os.X_OK):
            return path
    return name


def run(cmd, timeout=6, check=False):
    """Run a command; return its stdout ("" on error, None with check).

    When the timeout expires the whole process group is killed: no command
    is left hanging in the background.

    The stdout is read by apps, not people: system tools answer in English
    (LC_ALL=C.UTF-8) whatever language is selected (e.g. "nmcli radio wifi"
    prints "enabled", not its localized equivalent). ZETA programs (zeta-*)
    keep the user's language: they may show notifications.
    """
    env = None
    if not os.path.basename(str(cmd[0] if cmd else "")).startswith("zeta-"):
        env = dict(os.environ, LC_ALL="C.UTF-8", LANGUAGE="C")
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, text=True, start_new_session=True,
                             env=env)
    except OSError:
        return None if check else ""
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.communicate()
        return None if check else ""
    if check and p.returncode != 0:
        return None
    return out


def spawn(cmd):
    """Start a program detached from the app (does not wait)."""
    try:
        subprocess.Popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def _new_file_mode(path):
    """The permissions a rewritten file keeps: those of the file it replaces,
    else what open() would give a new one (0666 less the umask, read without
    changing it: os.umask would race with other threads)."""
    try:
        return os.stat(path).st_mode & 0o7777
    except OSError:
        pass
    umask = 0o022
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("Umask:"):
                    umask = int(line.split()[1], 8)
                    break
    except (OSError, ValueError, IndexError):
        pass
    return 0o666 & ~umask


class atomic_file:
    """Write a whole file so that a reader never sees half of it:

        with atomic_file(path, 0o600) as f:
            json.dump(data, f)

    The text goes to a temporary file with a unique name in the same folder
    (two processes saving the same file at once never write into each
    other's temporary file, as they did with a fixed "path.tmp"), then
    os.replace puts it in place. On an error the temporary file is removed
    and the old file is left as it was; the error (OSError) is raised as
    open() would. perms: the permissions (default: those of the file being
    replaced, else the usual ones of a new file). binary=True for bytes;
    other keywords (newline, errors) go to the text file."""

    def __init__(self, path, perms=None, binary=False, **text_options):
        self.path = os.fspath(path)
        self.perms, self.binary = perms, binary
        self.options = {} if binary else dict({"encoding": "utf-8"}, **text_options)
        self.tmp, self.file = None, None

    def __enter__(self):
        import tempfile
        folder, name = os.path.split(self.path)
        fd, self.tmp = tempfile.mkstemp(prefix="." + name + ".", suffix=".tmp", dir=folder or ".")
        try:
            self.file = os.fdopen(fd, "wb" if self.binary else "w", **self.options)
        except BaseException:
            os.close(fd)
            self._drop()
            raise
        return self.file

    def __exit__(self, kind, error, trace):
        try:
            self.file.close()
            if kind is None:
                os.chmod(self.tmp, _new_file_mode(self.path) if self.perms is None else self.perms)
                os.replace(self.tmp, self.path)
                return False
        except BaseException:
            self._drop()
            raise
        self._drop()
        return False

    def _drop(self):
        try:
            os.unlink(self.tmp)
        except OSError:
            pass


def atomic_write(path, data, perms=None):
    """atomic_file for data already in memory (str is written as UTF-8)."""
    with atomic_file(path, perms, binary=isinstance(data, bytes)) as f:
        f.write(data)


class locked:
    """Hold an exclusive lock on a file while it is read, changed and saved,
    so that two processes doing it at once (Settings and zeta-core on the
    same JSON) never lose one of the two changes:

        with locked(path):
            data = load()
            data[key] = value
            save(data)

    The lock is a hidden file next to it (".name.lock", flock): the file
    itself is replaced by atomic_file, so it cannot carry the lock. When the
    lock file cannot be made (a read-only folder) the work goes on unlocked,
    as it did before: saving must never fail because of the lock."""

    def __init__(self, path):
        folder, name = os.path.split(os.fspath(path))
        self.lock_path = os.path.join(folder or ".", "." + name + ".lock")
        self.fd = None

    def __enter__(self):
        import fcntl
        try:
            os.makedirs(os.path.dirname(self.lock_path), exist_ok=True)
            self.fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        except OSError:
            self._close()
        return self

    def __exit__(self, *_error):
        self._close()
        return False

    def _close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)           # closing releases the lock
            except OSError:
                pass
            self.fd = None


# Every ZETA RAYS notification sent through notify() carries this app name:
# the per-app rules of Settings › Notifications and the history group by it.
# (The assistant's own notifications use "ZETA" and ZETA Watch "ZETA WATCH":
# those names are kept as they are, users have rules made for them.)
NOTIFY_APP = "ZETA RAYS"


def notify_command(title, text="", icon=None, timeout_ms=None, urgency=None, extra=()):
    """The notify-send command of a ZETA RAYS notification. extra: more
    options (actions, -w), placed before the title."""
    cmd = ["notify-send", "-a", NOTIFY_APP]
    if icon:
        cmd += ["-i", icon]
    if urgency:
        cmd += ["-u", urgency]
    if timeout_ms is not None:
        cmd += ["-t", str(int(timeout_ms))]
    return cmd + list(extra) + [title, text]


def notify(title, text="", icon=None, timeout_ms=None, urgency=None, wait=False):
    """Show a notification; never raises, True when notify-send ran.
    wait=True returns once notify-send is done (at most 5 s): for a program
    that is about to exit or to close its window."""
    cmd = notify_command(title, text, icon, timeout_ms, urgency)
    if not wait:
        return spawn(cmd)
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=5)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
