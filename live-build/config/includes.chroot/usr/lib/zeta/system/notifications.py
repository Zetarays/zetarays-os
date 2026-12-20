# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Do Not Disturb, per-app rules and the notification history (mako).

No GTK here (zeta-selftest and zeta-appearance use it too). The D-Bus calls
are made by the panel (ui/notification_view.py) with Gio, asynchronously.

mako keeps the last notifications in memory (max-history in its config) but
has no "clear history" command. "Clear" therefore remembers, for this mako
process, the newest notification id at that moment, and the panel hides the
older ones. A new mako process (after a restart) starts with an empty
history and ids from 1 again: the mark of the old process no longer applies.

So that the history survives a restart of mako (or of the session), the
panel saves the last HISTORY_LIMIT entries to
~/.local/state/zeta/notifications.json each time it reads them from mako.
Nothing runs in the background for this: no daemon, no polling.

Per-app rules (Settings > Notifications) live in
~/.config/zeta/notification-rules.json as {"App name": mode}; zeta-appearance
turns them into mako [app-name="..."] sections (mako_rules below).
"""
import html
import json
import os
import re
import shlex

from system import load_json, save_json

DND_MODE = "do-not-disturb"
BUS_NAME = "org.freedesktop.Notifications"
MAKO_PATH = "/fr/emersion/Mako"
MAKO_IFACE = "fr.emersion.Mako"

RULES_FILE = os.path.expanduser("~/.config/zeta/notification-rules.json")
# show: as usual; silent: no sound; history: straight to the history, never
# on screen; mute: discarded. Critical notifications always appear.
RULE_MODES = ("show", "silent", "history", "mute")
HISTORY_LIMIT = 50
# The sound played for a new notification when Settings turns it on: the
# first file that exists (pw-play reads Ogg and WAV).
SOUND_FILES = ("/usr/share/sounds/zeta/notification.oga",
               "/usr/share/sounds/freedesktop/stereo/message.oga")


def _marker():
    run = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(run, "zeta", "notifications-cleared")


def cleared_mark():
    """(mako pid, newest id when "Clear" was pressed) or (0, 0)."""
    d = load_json(_marker(), {})
    try:
        return int(d.get("pid", 0)), int(d.get("id", 0))
    except (TypeError, ValueError):
        return 0, 0


def mark_cleared(pid, newest_id):
    save_json(_marker(), {"pid": int(pid), "id": int(newest_id)}, folder_mode=0o700)


def _id(n):
    try:
        return int(n.get("id", 0) or 0)
    except (TypeError, ValueError):
        return 0


def busctl_items(texts):
    """The notifications in mako's replies to ListNotifications and
    ListHistory as `busctl --json=short` prints them (one reply per text):
    dicts {"id", "app-name", "summary", "body"} with the values unwrapped,
    each id once (the first reply wins)."""
    out, seen = [], set()
    for text in texts:
        try:
            items = json.loads(text)["data"][0]
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        for n in items if isinstance(items, list) else []:
            if not isinstance(n, dict):
                continue
            item = {k: (v.get("data") if isinstance(v, dict) else v) for k, v in n.items()
                    if k in ("id", "app-name", "summary", "body")}
            if _id(item) not in seen:
                seen.add(_id(item))
                out.append(item)
    return out


def not_cleared(items, pid):
    """The notifications (dicts with "id") still to show, newest first."""
    mark_pid, mark_id = cleared_mark()
    keep = [n for n in items
            if not (pid and mark_pid == pid and _id(n) <= mark_id)]
    return sorted(keep, key=_id, reverse=True)


def plain(value):
    """Text of a field: strings only, without the markup (<b>, <i>, links)
    that mako and some apps use in the body."""
    if not isinstance(value, str):
        return ""
    return html.unescape(re.sub(r"<[^>]*>", "", value)).strip()


# --- per-app rules ---
def clean_app_name(name):
    """The app name as mako matches it, or "" when it cannot be used in a
    rule (empty, too long, control characters, or quotes and backslashes
    that the mako criteria syntax would have to escape)."""
    if not isinstance(name, str):
        return ""
    name = name.strip()
    if not name or len(name) > 128:
        return ""
    if any(ord(c) < 32 or ord(c) == 127 or c in '"\\' for c in name):
        return ""
    return name


def clean_rules(data):
    """Only valid entries; "show" is the default and is not stored."""
    if not isinstance(data, dict):
        return {}
    out = {}
    for app, mode in data.items():
        app = clean_app_name(app)
        if app and mode in RULE_MODES and mode != "show":
            out[app] = mode
    return out


def load_rules(path=None):
    try:
        with open(path or RULES_FILE, encoding="utf-8") as f:
            return clean_rules(json.load(f))
    except (OSError, ValueError):
        return {}


def _write_json(path, data, mode=0o644):
    from system import save_json
    save_json(path, data, mode, folder_mode=0o700, ensure_ascii=False, indent=1)


def save_rules(rules, path=None):
    _write_json(path or RULES_FILE, clean_rules(rules))


def set_rule(rules, app, mode):
    """A copy of rules with app set to mode ("show" removes the rule)."""
    out = dict(clean_rules(rules))
    app = clean_app_name(app)
    if not app or mode not in RULE_MODES:
        return out
    if mode == "show":
        out.pop(app, None)
    else:
        out[app] = mode
    return out


def sound_file():
    """The notification sound on this system, or "" when there is none."""
    return next((p for p in SOUND_FILES if os.path.isfile(p)), "")


def sound_command(path):
    """The mako on-notify action that plays path."""
    return "exec pw-play %s" % shlex.quote(path)


def mako_rules(rules, duration_ms):
    """mako config sections for the per-app rules (to be placed after the
    global options and before the Do Not Disturb sections, which still win).

    "history" and "mute" make the notification invisible and let it expire
    at once (ignore-timeout: the app's own timeout does not count); "mute"
    also keeps it out of the history. A critical notification of the same
    app (battery almost empty...) is restored: it always appears."""
    out = []
    rules = clean_rules(rules)
    for app in sorted(rules):
        mode = rules[app]
        crit = 'app-name="%s"' % app
        out.append("[%s]" % crit)
        out.append("on-notify=none")
        if mode in ("history", "mute"):
            out += ["invisible=1", "ignore-timeout=1", "default-timeout=1"]
        if mode == "mute":
            out.append("history=0")
        out.append("")
        if mode in ("history", "mute"):
            out += ["[%s urgency=critical]" % crit, "invisible=0", "ignore-timeout=0",
                    "default-timeout=%d" % int(duration_ms), "history=1", ""]
    return "\n".join(out)


# --- saved history ---
def history_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "zeta", "notifications.json")


def entry_key(n, pid):
    """A stable identity for a mako notification: the mako process and the
    id, or (pid unknown) a digest of its content."""
    ident = _id(n)
    if pid and ident:
        return "%d:%d" % (int(pid), ident)
    import hashlib          # rare case: OpenSSL stays out of the resident panels
    raw = "\x1f".join(str(n.get(k, "")) for k in ("app-name", "summary", "body"))
    return "h:" + hashlib.sha1(("%s\x1f%d" % (raw, ident)).encode("utf-8", "replace")).hexdigest()[:16]


def to_entry(n, pid, now):
    return {"key": entry_key(n, pid),
            "app": n.get("app-name").strip() if isinstance(n.get("app-name"), str) else "",
            "summary": plain(n.get("summary")), "body": plain(n.get("body")),
            "time": int(now)}


def clean_history(data, limit=HISTORY_LIMIT):
    """Valid saved entries only (a hand-edited or truncated file never breaks
    the panel)."""
    if not isinstance(data, list):
        return []
    out, seen = [], set()
    for e in data:
        if not isinstance(e, dict) or not isinstance(e.get("key"), str) or e["key"] in seen:
            continue
        seen.add(e["key"])
        try:
            when = int(e.get("time", 0))
        except (TypeError, ValueError):
            when = 0
        out.append({"key": e["key"],
                    "app": e["app"] if isinstance(e.get("app"), str) else "",
                    "summary": e["summary"] if isinstance(e.get("summary"), str) else "",
                    "body": e["body"] if isinstance(e.get("body"), str) else "",
                    "time": when})
        if len(out) >= limit:
            break
    return out


def merge_history(stored, live, pid, now, limit=HISTORY_LIMIT):
    """The saved entries plus the mako notifications not saved yet (those
    are newer: they go first, newest first), at most limit."""
    stored = clean_history(stored, limit)
    known = {e["key"] for e in stored}
    fresh = []
    for n in sorted(live, key=_id, reverse=True):
        e = to_entry(n, pid, now)
        if e["key"] not in known:
            known.add(e["key"])
            fresh.append(e)
    return (fresh + stored)[:limit]


def load_history(path=None):
    try:
        with open(path or history_path(), encoding="utf-8") as f:
            return clean_history(json.load(f))
    except (OSError, ValueError):
        return []


def save_history(entries, path=None):
    """Private to the user: notifications may contain personal text."""
    _write_json(path or history_path(), clean_history(entries), mode=0o600)


def group_by_app(entries):
    """[(app, [entries])]: one group per app, in the order of each app's
    newest entry (the entries are newest first)."""
    groups = {}
    for e in entries:
        groups.setdefault(e.get("app", ""), []).append(e)
    return list(groups.items())


def known_apps(entries, rules):
    """Apps to offer a rule for: those seen in the history and those that
    already have one, sorted by name."""
    names = {clean_app_name(e.get("app", "")) for e in entries} | set(clean_rules(rules))
    names.discard("")
    return sorted(names, key=str.casefold)
