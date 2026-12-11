# SPDX-License-Identifier: GPL-3.0-or-later
"""Reminders, timers, alarms and notes: the store and the waiting.

The store is one SQLite file, ~/.local/share/zeta/reminders.db (0600):

  reminders(id, text, due, repeat, created, done, kind, fired)
      kind: reminder | timer | alarm; due, created, fired: Unix seconds;
      done: 0 pending, 1 delivered (or reported as missed), 2 canceled;
      repeat: "", daily, weekdays, weekly:<0-6>, monthly:<1-31>
  notes(id, text, created)
  state(key, value)     the question ZETA is waiting an answer to, the
                        missed items not shown yet, where the notes file is

Waiting costs nothing: every pending item is a transient systemd user timer

  systemd-run --user --unit=zeta-remind-<id>-<due> --on-calendar=... \
      /usr/libexec/zeta-remind <id> <due>          (--on-active for timers)

No process of ZETA runs while waiting and nothing is polled. The unit name
carries the due time because an item is armed again from inside its own
firing service (a repeat, "in 10 minutes"): the old name is still taken then.
A repeating item is always armed for its next occurrence only; when it fires
it is armed for the following one.

Transient timers do not survive a logout or a reboot. At login
`zeta-remind --rearm` (called by zeta-desktop-session) creates the timers of
the pending items again and puts aside the ones whose time passed while the
computer was off: they are shown once, in one notification, as soon as the
notification service of the new session is there.

When an item fires (fire): the row is marked first, so a crash can never
make it fire twice; then a notification that stays until it is closed (with
"Done" and "In 10 minutes"), the text read aloud once if ZETA's voice is
on, and for timers and alarms a short sound repeated until the notification
is closed, 60 seconds at most.

The commands run go through RUN, so the tests replace it and never call
systemd.
"""
from __future__ import annotations

import html
import json
import os
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from i18n import language, ntr, tr
from i18n_data import load

from . import timeparse

_W = load("reminders")

DB = os.path.expanduser("~/.local/share/zeta/reminders.db")
HELPER = "/usr/libexec/zeta-remind"
UNIT_PREFIX = "zeta-remind-"
KINDS = ("reminder", "timer", "alarm")
PENDING, DELIVERED, CANCELED = 0, 1, 2

SNOOZE_SECONDS = 600          # "In 10 minutes"
RING_SECONDS = 60             # a timer or an alarm rings this long at most
RING_PAUSE = 1.5              # silence between two rings
ACTION_WAIT = 600             # how long a click on "In 10 minutes" is waited for
LATE_SECONDS = 120            # fired this late: the notification says when it was due
KEEP_DONE_DAYS = 30           # delivered and canceled items are forgotten after this
MAX_PENDING = 500
MAX_TEXT = 500
MISSED_SHOWN = 8              # lines in the notification of the missed items
NOTIFY_SERVICE = "org.freedesktop.Notifications"
NOTIFY_WAIT = 90              # seconds the missed notice waits for that service at login
CATEGORY = "x-zeta.reminder"
PROTECTED_LIST = "/etc/zeta/protected-paths"

# Sounds already in the system (sound-theme-freedesktop): the first that exists
SOUNDS = {
    "alarm": ("/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga",
              "/usr/share/sounds/freedesktop/stereo/complete.oga",
              "/usr/share/sounds/zeta/notification.oga"),
    "timer": ("/usr/share/sounds/freedesktop/stereo/complete.oga",
              "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga",
              "/usr/share/sounds/zeta/notification.oga"),
}
ICONS = {"reminder": "zeta-bell", "timer": "zeta-clock", "alarm": "zeta-clock"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL DEFAULT '',
    due INTEGER NOT NULL,
    repeat TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'reminder',
    fired INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS reminders_due ON reminders(done, due);
"""


@dataclass
class Item:
    id: int
    text: str
    due: int
    repeat: str
    created: int
    done: int
    kind: str
    fired: int = 0

    @property
    def when(self) -> datetime:
        return datetime.fromtimestamp(self.due)


@dataclass
class Note:
    id: int
    text: str
    created: int


def _run(cmd, timeout=20):
    """(code, stdout, stderr) of a command; never an exception."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return 127, "", "%s: not found" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as e:
        return 1, "", str(e)


RUN = _run        # the tests put a fake here


# ================================================================ the calendar feed
# After each successful add or change of the user's store, the reminders are
# written again as a calendar (agenda.refresh_feed: reminders.ics, a few ms).
# It runs on a thread so the answer never waits for it; changes made while it
# runs are folded into one more pass; an error only leaves the file as it was.
def _write_feed(path: str) -> None:
    from . import agenda
    agenda.refresh_feed(path)


FEED_WRITER = _write_feed         # the tests put a fake here
_feed_lock = threading.Lock()
_feed = {"dirty": None, "thread": None}


def _feed_worker() -> None:
    while True:
        with _feed_lock:
            path, _feed["dirty"] = _feed["dirty"], None
            if path is None:
                _feed["thread"] = None
                return
        try:
            FEED_WRITER(path)
        except Exception:  # noqa: BLE001 - the calendar file is only a view of the store
            pass


def refresh_feed(path: str) -> None:
    """Rewrite the calendar feed soon (only for the user's own store). Never
    raises, never blocks."""
    try:
        if os.path.abspath(path) != os.path.abspath(DB):
            return
        with _feed_lock:
            _feed["dirty"] = path
            if _feed["thread"] is not None:
                return
            _feed["thread"] = threading.Thread(target=_feed_worker, name="zeta-calendar-feed")
            thread = _feed["thread"]
        thread.start()
    except Exception:  # noqa: BLE001
        with _feed_lock:
            _feed["thread"] = None


# ================================================================ the store
class Store:
    """The SQLite file. Opened on first use; every change is committed at
    once (the firing helper and the ZETA window may write at the same time:
    SQLite's own lock, with a timeout, keeps them apart)."""

    def __init__(self, path: str | None = None):
        self.path = path or DB
        self._db = None

    @property
    def db(self):
        if self._db is None:
            self._db = self._open()
        return self._db

    def _connect(self):
        folder = os.path.dirname(self.path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        if not os.path.exists(self.path):
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        elif os.stat(self.path).st_mode & 0o077:
            os.chmod(self.path, 0o600)
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.execute("PRAGMA secure_delete=ON")       # a deleted note leaves the file
        db.executescript(_SCHEMA)
        return db

    def _open(self):
        try:
            return self._connect()
        except sqlite3.DatabaseError:
            # a damaged file is set aside, like memory.db: a new one is started
            os.replace(self.path, "%s.damaged-%d" % (self.path, int(time.time())))
            return self._connect()

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    # --- reminders, timers, alarms ----------------------------------------
    _COLUMNS = "id, text, due, repeat, created, done, kind, fired"

    def add(self, text: str, due: int, kind: str = "reminder", repeat: str = "",
            now: int | None = None) -> Item:
        if kind not in KINDS:
            raise ValueError(kind)
        cur = self.db.execute(
            "INSERT INTO reminders(text, due, repeat, created, kind) VALUES (?, ?, ?, ?, ?)",
            ((text or "").strip()[:MAX_TEXT], int(due), repeat or "",
             int(now if now is not None else time.time()), kind))
        refresh_feed(self.path)
        return self.get(cur.lastrowid)

    def get(self, item_id: int) -> Item | None:
        row = self.db.execute("SELECT %s FROM reminders WHERE id = ?" % self._COLUMNS,
                              (int(item_id),)).fetchone()
        return Item(*row) if row else None

    def pending(self, kind: str | None = None) -> list[Item]:
        """What is still to come (or overdue), soonest first."""
        sql = "SELECT %s FROM reminders WHERE done = 0" % self._COLUMNS
        args: tuple = ()
        if kind:
            sql, args = sql + " AND kind = ?", (kind,)
        return [Item(*r) for r in self.db.execute(sql + " ORDER BY due, id", args)]

    def update(self, item_id: int, **fields) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("text", "due", "repeat", "done", "fired")}
        if allowed:
            self.db.execute("UPDATE reminders SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in allowed),
                            tuple(allowed.values()) + (int(item_id),))
            refresh_feed(self.path)

    def last_fired(self, now: int, within: int = 3600) -> Item | None:
        """The item that fired most recently (to postpone it by voice)."""
        row = self.db.execute(
            "SELECT %s FROM reminders WHERE fired >= ? ORDER BY fired DESC, id DESC LIMIT 1" % self._COLUMNS,
            (int(now) - within,)).fetchone()
        return Item(*row) if row else None

    def recently_fired(self, now: int, within: int) -> list[Item]:
        return [Item(*r) for r in self.db.execute(
            "SELECT %s FROM reminders WHERE fired >= ? ORDER BY fired DESC" % self._COLUMNS,
            (int(now) - within,))]

    def prune(self, now: int) -> None:
        """Forget what was delivered or canceled long ago."""
        self.db.execute("DELETE FROM reminders WHERE done != 0 AND due < ? AND fired < ?",
                        (int(now) - KEEP_DONE_DAYS * 86400,) * 2)

    # --- notes ------------------------------------------------------------
    def add_note(self, text: str, now: int | None = None) -> Note:
        cur = self.db.execute("INSERT INTO notes(text, created) VALUES (?, ?)",
                              (" ".join((text or "").split())[:MAX_TEXT * 4],
                               int(now if now is not None else time.time())))
        return self.note(cur.lastrowid)

    def note(self, note_id: int) -> Note | None:
        row = self.db.execute("SELECT id, text, created FROM notes WHERE id = ?", (int(note_id),)).fetchone()
        return Note(*row) if row else None

    def notes(self) -> list[Note]:
        """Every note, newest first."""
        return [Note(*r) for r in self.db.execute("SELECT id, text, created FROM notes ORDER BY created DESC, id DESC")]

    def delete_note(self, note_id: int) -> None:
        self.db.execute("DELETE FROM notes WHERE id = ?", (int(note_id),))

    # --- small values -----------------------------------------------------
    def state(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row[0])
        except ValueError:
            return default

    def set_state(self, key: str, value) -> None:
        if value is None:
            self.db.execute("DELETE FROM state WHERE key = ?", (key,))
        else:
            self.db.execute("INSERT OR REPLACE INTO state(key, value) VALUES (?, ?)",
                            (key, json.dumps(value, ensure_ascii=False)))

    def change_state(self, key: str, change):
        """Read, change and write one value as one step: two reminders
        firing at the same second (two processes) do not undo each
        other's change. `change(old value or None)` returns the new value
        (None removes it), which is returned too."""
        db = self.db
        db.execute("BEGIN IMMEDIATE")
        try:
            value = change(self.state(key))
            self.set_state(key, value)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return value


# ================================================================ words
def kind_name(kind: str) -> str:
    return {"timer": tr("timer"), "alarm": tr("alarm")}.get(kind, tr("reminder"))


def label(item) -> str:
    """What the item is, in a few words: its text, or "timer", "alarm"."""
    text = item["text"] if isinstance(item, dict) else item.text
    kind = item["kind"] if isinstance(item, dict) else item.kind
    if kind == "reminder":
        return text or tr("reminder")
    return "%s (%s)" % (kind_name(kind), text) if text else kind_name(kind)


def line(item: Item, now: int, day_known: bool = False) -> str:
    """One line of a list: "tomorrow at 17:00: call Marco"."""
    current = datetime.fromtimestamp(now)
    if item.kind == "timer" and item.due > now:
        return tr("{what}: {left} left").format(what=label(item),
                                               left=timeparse.describe_duration(item.due - now))
    when = timeparse.clock(item.when) if day_known else timeparse.describe(item.when, current)
    text = "%s: %s" % (when, label(item))
    if item.repeat:
        text += " (%s)" % timeparse.describe_repeat(item.repeat)
    return text


def occurs_on(item: Item, day) -> bool:
    """Is the item due on that day? A repeating item also on the days after
    its next occurrence."""
    first = item.when
    if first.date() == day:
        return True
    if not item.repeat or first.date() > day:
        return False
    start = datetime(day.year, day.month, day.day)
    nxt = timeparse.next_occurrence(item.repeat, first.hour, first.minute, start - timedelta(seconds=1))
    return nxt is not None and nxt.date() == day


def next_due(item: Item, now: int) -> int:
    """The next occurrence of a repeating item after `now` (and after the
    one that has just passed)."""
    first = item.when
    after = max(datetime.fromtimestamp(now), first)
    nxt = timeparse.next_occurrence(item.repeat, first.hour, first.minute, after)
    return int(nxt.timestamp()) if nxt else 0


# ================================================================ the waiting
def unit_name(item: Item) -> str:
    return "%s%d-%d" % (UNIT_PREFIX, item.id, item.due)


def timer_command(item: Item, now: int) -> list[str]:
    """The systemd-run command that makes the item fire.

    A calendar time is given in UTC, so a change of time zone or of
    daylight saving between now and then cannot move it. Timers count from
    now (--on-active), as do items due within seconds: a calendar time that
    has just passed would never elapse. AccuracySec: a systemd timer may
    otherwise fire up to a minute late."""
    cmd = ["systemd-run", "--user", "--quiet", "--collect", "--unit=" + unit_name(item),
           "--description=ZETA %s %d" % (item.kind, item.id),
           "--timer-property=AccuracySec=1s"]
    left = item.due - int(now)
    if item.kind == "timer" or left < 5:
        cmd.append("--on-active=%ds" % max(1, left))
    else:
        cmd.append("--on-calendar=" + datetime.fromtimestamp(item.due, timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"))
    return cmd + [HELPER, str(item.id), str(item.due)]


def arm(item: Item, now: int | None = None) -> tuple[bool, str]:
    """Create the timer. (True, "") or (False, why not)."""
    rc, out, err = RUN(timer_command(item, int(now if now is not None else time.time())))
    return rc == 0, (err or out or "systemd-run: %d" % rc) if rc else ""


def is_armed(item: Item) -> bool:
    rc, out, _err = RUN(["systemctl", "--user", "is-active", unit_name(item) + ".timer"])
    return rc == 0 and out.strip() == "active"


def disarm(item_id: int) -> None:
    """Stop the timers of the item, whatever time they were set for."""
    RUN(["systemctl", "--user", "stop", "%s%d-*.timer" % (UNIT_PREFIX, int(item_id))])


def _alive(data, now: int) -> dict:
    return {k: v for k, v in (data if isinstance(data, dict) else {}).items()
            if isinstance(v, list) and len(v) == 2 and now - int(v[1]) <= ACTION_WAIT + RING_SECONDS}


def _ringing(store: "Store", now: int) -> dict:
    """{item id: firing unit} of what is ringing or showing right now
    (written by fire; entries too old to be alive are dropped)."""
    return _alive(store.state("ringing"), now)


def stop_ringing(store: "Store", item_ids, now: int | None = None) -> list[str]:
    """Stop the firing services of these items: the sound stops at once.
    Only the unit that fired is named, never a pattern: the timer of the
    next occurrence of a repeating item has a service of its own."""
    now = int(now if now is not None else time.time())
    alive = _ringing(store, now)
    units = [alive[str(i)][0] + ".service" for i in item_ids if str(i) in alive]
    if units:
        RUN(["systemctl", "--user", "stop"] + units)
        gone = {str(i) for i in item_ids}
        store.change_state("ringing", lambda old: {k: v for k, v in _alive(old, now).items()
                                                   if k not in gone} or None)
    return units


def armed_units() -> set | None:
    """The names of the timers that exist, or None when the user's systemd
    manager cannot be asked."""
    rc, out, _err = RUN(["systemctl", "--user", "list-units", "--type=timer", "--all", "--plain",
                         "--no-legend", "--no-pager", UNIT_PREFIX + "*"])
    if rc != 0:
        return None
    return {ln.split()[0] for ln in out.splitlines() if ln.split()}


@dataclass
class Rearmed:
    armed: list
    missed: list
    failed: list
    error: str = ""


def rearm(store: Store, now: int | None = None) -> Rearmed:
    """At login: every pending item gets its timer back; the ones whose time
    passed while nothing could fire them are put aside for show_missed (a
    repeating one is also moved to its next occurrence)."""
    now = int(now if now is not None else time.time())
    store.prune(now)
    loaded = armed_units()
    if loaded is None:
        return Rearmed([], [], [], "systemctl --user")
    out = Rearmed([], [], [])
    for item in store.pending():
        if unit_name(item) + ".timer" in loaded:
            continue                               # still waiting (or firing right now)
        if item.due <= now:
            out.missed.append(item)
            if not item.repeat:
                store.update(item.id, done=DELIVERED)
                continue
            store.update(item.id, due=next_due(item, now))
            item = store.get(item.id)
        ok, _err = arm(item, now)
        (out.armed if ok else out.failed).append(item)
    if out.missed:
        store.set_state("missed", (store.state("missed") or []) + [
            {"id": m.id, "text": m.text, "due": m.due, "kind": m.kind, "repeat": m.repeat}
            for m in out.missed])
    return out


def missed_notification(entries: list, now: int) -> list[str]:
    """The notify-send command that lists what was missed."""
    current = datetime.fromtimestamp(now)
    n = len(entries)
    lines = [ntr("{n} reminder was due while the computer was off:",
                 "{n} reminders were due while the computer was off:", n).format(n=n)]
    for e in entries[:MISSED_SHOWN]:
        lines.append("• %s: %s" % (timeparse.describe(datetime.fromtimestamp(e["due"]), current), label(e)))
    if n > MISSED_SHOWN:
        more = n - MISSED_SHOWN
        lines.append(ntr("…and {n} more.", "…and {n} more.", more).format(n=more))
    return ["notify-send", "-a", "ZETA", "-i", ICONS["reminder"], "-u", "normal", "-t", "0",
            "-c", CATEGORY, tr("Missed reminders"), html.escape("\n".join(lines), quote=False)]


def show_missed(store: Store, now: int | None = None, wait: bool = True) -> int:
    """Show, once, the items put aside by rearm. They stay put aside until
    the notification has really been sent. Returns how many were shown."""
    entries = store.state("missed") or []
    if not entries:
        return 0
    if wait:
        # at login the notification service starts a little after us: wait
        # for its name on the bus (an event, not a loop)
        RUN(["gdbus", "wait", "--session", "--timeout", str(NOTIFY_WAIT), NOTIFY_SERVICE],
            timeout=NOTIFY_WAIT + 10)
    rc, _out, _err = RUN(missed_notification(entries, int(now if now is not None else time.time())))
    if rc != 0:
        return 0
    store.set_state("missed", None)
    return len(entries)


# ================================================================ when it fires
def notification(item: Item, now: int) -> tuple[list[str], str]:
    """(the notify-send command, the sentence for the voice).

    The notification is critical, so it also shows during Do Not Disturb
    (the user asked for it at this time), and it never expires. "Done" is
    the default action: with a notification service that draws no buttons
    (mako) a click on the notification is "Done"."""
    when = timeparse.clock(item.when)
    if item.kind == "timer":
        title = tr("Timer finished")
        body = item.text or timeparse.describe_duration(item.due - item.created)
        spoken = (tr("The timer for {label} has finished.").format(label=item.text) if item.text
                  else tr("The timer has finished."))
    elif item.kind == "alarm":
        title = tr("Alarm")
        body = when + ("\n" + item.text if item.text else "")
        spoken = tr("It's {time}.").format(time=when) + (" " + item.text if item.text else "")
    else:
        title = tr("Reminder")
        body = item.text or when
        spoken = tr("Reminder: {text}").format(text=item.text) if item.text else tr("Reminder.")
    if now - item.due > LATE_SECONDS:
        body += "\n" + tr("It was due {when}.").format(
            when=timeparse.describe(item.when, datetime.fromtimestamp(now)))
    cmd = ["notify-send", "-a", "ZETA", "-i", ICONS.get(item.kind, "zeta-bell"), "-u", "critical",
           "-t", "0", "-c", CATEGORY, "-A", "default=" + tr("Done"),
           "-A", "snooze=" + tr("In 10 minutes"), "--wait", title, html.escape(body, quote=False)]
    return cmd, spoken


def sound_file(kind: str) -> str:
    return next((p for p in SOUNDS.get(kind, ()) if os.path.isfile(p)), "")


def _play(path: str) -> None:
    try:
        subprocess.run(["pw-play", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


def _say(text: str, closed) -> None:
    """Read the text aloud once, if ZETA's voice is on; stop when the
    notification is closed."""
    try:
        from . import speech
        if not (speech.enabled() and speech.available()):
            return
        done = threading.Event()
        if not speech.say(text, on_done=done.set):
            return
        while not done.wait(0.3):
            if closed():
                speech.stop()
                return
    except Exception:  # noqa: BLE001 - a voice problem must never lose the reminder
        pass


def deliver(item: Item, now: int, popen=subprocess.Popen, play=_play, say=_say,
            clock=time.monotonic) -> str:
    """Show, say and ring. Returns the action clicked ("default", "snooze")
    or "" when the notification was closed or nobody answered."""
    cmd, spoken = notification(item, now)
    try:
        note = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        note = None
    start = clock()

    def closed():
        return note is None or note.poll() is not None

    sound = sound_file(item.kind) if item.kind in SOUNDS else ""
    if sound:
        play(sound)
    if not closed():
        say(spoken, closed)
    while sound and not closed() and clock() - start < RING_SECONDS:
        play(sound)
        try:
            note.wait(timeout=RING_PAUSE)
        except subprocess.TimeoutExpired:
            pass
    if note is None:
        return ""
    try:
        out, _err = note.communicate(timeout=max(1.0, ACTION_WAIT - (clock() - start)))
        return (out or "").strip()
    except subprocess.TimeoutExpired:
        # stop waiting for a click; KILL, not TERM: notify-send would close
        # the notification on its way out, and it must stay on screen
        note.kill()
        try:
            note.communicate(timeout=5)
        except (subprocess.SubprocessError, OSError):
            pass
        return ""


def snooze(store: Store, item: Item, due: int, now: int | None = None) -> tuple[Item, bool, str]:
    """Bring the item back at `due`. A repeating item keeps its series: the
    postponed one is a copy that fires once."""
    now = int(now if now is not None else time.time())
    if item.repeat:
        again = store.add(item.text, due, item.kind, now=now)
    else:
        disarm(item.id)
        store.update(item.id, due=int(due), done=PENDING)
        again = store.get(item.id)
    ok, err = arm(again, now)
    return again, ok, err


def fire(store: Store, item_id: int, due: int | None = None, now: int | None = None,
         show=None) -> str:
    """The timer of an item elapsed. Returns what happened: "gone" (deleted,
    canceled or already delivered), "stale" (the item was moved to another
    time after this timer was made), "fired" or "snoozed".

    `show(item, now)` replaces deliver() in the tests; with it, "In 10
    minutes" counts from `now` instead of from the moment of the click."""
    now = int(now if now is not None else time.time())
    item = store.get(item_id)
    if item is None or item.done != PENDING:
        return "gone"
    if due is not None and int(due) != item.due:
        return "stale"
    # marked before anything is shown: whatever happens next, it fires once
    if item.repeat:
        store.update(item.id, due=next_due(item, now), fired=now)
        arm(store.get(item.id), now)
    else:
        store.update(item.id, done=DELIVERED, fired=now)
    # for "stop the alarm" (stop_ringing); one step each, so two items
    # firing together keep both entries
    store.change_state("ringing", lambda old: dict(_alive(old, now), **{str(item.id): [unit_name(item), now]}))
    action = (show or deliver)(item, now)
    store.change_state("ringing", lambda old: {k: v for k, v in _alive(old, now).items()
                                               if k != str(item.id)} or None)
    if action == "snooze":
        clicked = now if show is not None else int(time.time())
        snooze(store, store.get(item.id), clicked + SNOOZE_SECONDS, clicked)
        return "snoozed"
    return "fired"


# ================================================================ the notes file
def _documents() -> str:
    """The user's Documents folder (its real, localized name)."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    home = os.path.expanduser("~")
    try:
        with open(os.path.join(config, "user-dirs.dirs"), encoding="utf-8", errors="replace") as f:
            for ln in f:
                key, sep, value = ln.strip().partition("=")
                if sep and key == "XDG_DOCUMENTS_DIR":
                    value = value.strip().strip('"')
                    if value.startswith("$HOME"):
                        value = home + value[len("$HOME"):]
                    if value.startswith("/") and os.path.realpath(value) != os.path.realpath(home):
                        return value
    except OSError:
        pass
    return os.path.join(home, "Documents")


def _protected(path: str) -> bool:
    """Inside a path nothing of ZETA RAYS may write to (/etc/zeta/protected-paths)."""
    real = os.path.realpath(path)
    try:
        with open(PROTECTED_LIST, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.split("#", 1)[0].strip()
                if ln.startswith("/"):
                    p = os.path.realpath(ln)
                    if real == p or real.startswith(p.rstrip("/") + "/"):
                        return True
    except OSError:
        pass
    return False


def notes_path(store: Store) -> str:
    """Where the readable copy of the notes lives: the file already in use,
    or "<Documents>/ZETA Notes.md" (the name follows the system language)."""
    known = store.state("notes_file")
    if isinstance(known, str) and os.path.isfile(known):
        return known
    names = _W["notes_file"]
    return os.path.join(_documents(), names.get(language(), names["en"]))


def export_notes(store: Store) -> str:
    """Rewrite the readable copy of the notes (found by the search panel,
    which indexes the text of the files in Documents). Returns its path, or
    "" when it was not written."""
    path = notes_path(store)
    folder = os.path.dirname(path)
    notes = store.notes()
    if not os.path.isdir(folder) or _protected(path) or (not notes and not os.path.exists(path)):
        return ""
    out = ["# " + tr("ZETA Notes"), "",
           tr("ZETA rewrites this file every time a note changes: what you edit here is lost. "
              "To add a note, tell ZETA “note that…”."), ""]
    for n in notes:
        out.append("- %s (%s)" % (n.text.replace("\n", " "),
                                  time.strftime("%Y-%m-%d %H:%M", time.localtime(n.created))))
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        os.replace(tmp, path)
    except OSError:
        return ""
    store.set_state("notes_file", path)
    return path


# ================================================================ the terminal
def cli(flag: str) -> int:
    """`zeta --reminders` and `zeta --notes`."""
    store = Store()
    now = int(time.time())
    if flag == "--notes":
        notes = store.notes()
        if not notes:
            print(tr("No notes yet. Say, for example: “note that the gate code is 4521”."))
            return 0
        for n in notes:
            print("%s  %s" % (time.strftime("%Y-%m-%d %H:%M", time.localtime(n.created)), n.text))
        return 0
    items = store.pending()
    if not items:
        print(tr("No reminders, timers or alarms are waiting."))
    loaded = armed_units() if items else set()
    for item in items:
        text = "[%d] %s" % (item.id, line(item, now))
        if item.due <= now:
            text += "  " + tr("(overdue)")
        elif loaded is not None and unit_name(item) + ".timer" not in loaded:
            text += "  " + tr("(not armed: it will be at the next login)")
        print(text)
    missed = store.state("missed") or []
    if missed:
        print(ntr("{n} missed reminder not shown yet.", "{n} missed reminders not shown yet.",
                  len(missed)).format(n=len(missed)))
    return 0
