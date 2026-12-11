# SPDX-License-Identifier: GPL-3.0-or-later
"""«Pick up where you left off» and scenes (5.0).

Sessions. save() notes what is open on the desktop: one entry per app (its
.desktop id, name, window class, the workspace of its latest window, the
window titles) and, for the apps that show them, the documents open in
their windows and the folders open in the file manager. It runs

  - right before a log out, a restart, a shut down or a suspend
    (system/power.py, and the logout/restart/shutdown capabilities through
    agent/cap_resume.py);
  - every 10 minutes while the graphical session lasts, through a transient
    systemd user timer created by zeta-session (`/usr/libexec/zeta-resume
    save timer`): nothing of ZETA runs in between, and the timer is gone
    with the session. A save that finds nothing changed writes nothing.

The records live in ~/.local/share/zeta/sessions.json (0600): one record per
Hyprland session and day (key "<instance>|<YYYY-MM-DD>"), at most
MAX_RECORDS, the oldest dropped.

What is never stored: the window titles of terminals (they show commands
and folders), of password managers, and anything of a private or incognito
browser window (the window is left out entirely); windows of other users
(apps started as administrator) and of ZETA's own panels; documents in
hidden folders, in the Trash, in temporary folders, in the paths listed in
/etc/zeta/protected-paths, or that look like keys and password databases.

Documents. A document counts as open when it was used in this session
(~/.local/share/recently-used.xbel, the list GTK and LibreOffice keep) AND its
name is in the title of one of the app's windows: the list of recent files
alone would reopen everything ever opened. File manager folders come from the
window title only when it names exactly one existing folder.

restore() reopens, from the record of the previous session, the apps that
are not open now, with their documents and folders, and moves each new window
to its workspace; it says what it reopened and what it could not.
summary() is a one-line description of that record for the greeting.

Scenes. A scene is a list of settings and apps: "work: Do Not Disturb,
the browser and the mail". The user's scenes are in ~/.config/zeta/scenes.json;
three ready ones (work, movie, study) come from the language data
(i18n-data/resume.json) and can be replaced or deleted. scene_calls() turns
a scene into the capability calls that agent/cap_resume.py runs one by one
through agent.execute, so every setting is its own journal entry with its
own Undo.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import unquote, urlparse

from i18n import language, ntr, speaking_language, tr
from i18n_data import load

from .agent import state as S

HOME = S.HOME
DATA_HOME = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
SESSIONS = os.path.join(HOME, ".local", "share", "zeta", "sessions.json")
SCENES = os.path.join(HOME, ".config", "zeta", "scenes.json")
XBEL = os.path.join(DATA_HOME, "recently-used.xbel")
MINIMIZED = os.path.join(HOME, ".cache", "zeta", "windows.json")
PROTECTED_LIST = "/etc/zeta/protected-paths"

MAX_RECORDS = 30                 # about a month of days
MAX_APPS = 30
MAX_TITLES = 4                   # window titles kept per app
TITLE_LENGTH = 120
MAX_DOCUMENTS = 8                # per app
XBEL_LIMIT = 16 * 1024 * 1024    # a larger recently-used list is not read
WAIT = 20.0                      # seconds restore() waits for the new windows
SCENE_NAME_LENGTH = 40

# What the desktop is made of, not apps the user opened: never saved.
OWN_IDS = {"zeta-core", "zeta-install-system", "zeta-install-program", "zeta-welcome",
           "zeta-text-capture", "zeta-screenshot", "zeta-share", "zeta-search"}
OWN_CLASS_PREFIX = "org.zetarays."
OWN_CLASSES_KEPT = {"org.zetarays.settings", "org.zetarays.monitor", "org.zetarays.security",
                    "org.zetarays.server"}
# Password managers (no window title is ever stored): ids and classes, plus
# any app whose .desktop keywords speak of passwords or keyrings.
PASSWORD_APPS = {"keepassxc", "org.keepassxc.keepassxc", "keepass2", "keepass", "bitwarden",
                 "com.bitwarden.desktop", "1password", "enpass", "qtpass", "seahorse",
                 "org.gnome.seahorse.application", "org.gnome.world.secrets", "secrets",
                 "gnome-passwordsafe", "passwordsafe", "kwalletmanager5", "kwalletmanager",
                 "org.kde.kwalletmanager5", "gopass-ui", "keeweb", "authenticator",
                 "com.belmoussaoui.authenticator"}
PASSWORD_KEYWORDS = ("password", "keyring", "passphrase", "vault", "2fa", "otp")
TERMINAL_APPS = {"foot", "footclient", "kitty", "alacritty", "wezterm", "org.wezfurlong.wezterm",
                 "xterm", "uxterm", "konsole", "org.kde.konsole", "gnome-terminal",
                 "org.gnome.terminal", "org.gnome.console", "kgx", "xfce4-terminal", "tilix",
                 "com.gexperts.tilix", "terminator", "lxterminal", "qterminal", "sakura",
                 "st", "urxvt", "rxvt", "ghostty", "com.mitchellh.ghostty", "blackbox",
                 "com.raggesilver.blackbox", "zeta-terminal"}
FILE_MANAGERS = {"thunar", "org.gnome.nautilus", "nautilus", "nemo", "caja", "pcmanfm",
                 "pcmanfm-qt", "org.kde.dolphin", "dolphin"}
# Documents never noted, whatever their folder: keys, certificates, password
# databases, encrypted files.
SECRET_EXTENSIONS = (".kdbx", ".kdb", ".psafe3", ".agilekeychain", ".opvault", ".1pif", ".gpg",
                     ".pgp", ".asc", ".key", ".pem", ".p12", ".pfx", ".jks", ".keystore",
                     ".ovpn", ".age", ".sig", ".token", ".secret")

_W = load("resume")
_PRIVATE = re.compile(_W["private_titles"])

# The world as seen by this module; tools/tests/test_resume.py replaces them.
CLIENTS = S.windows
APP_OF = S.app_of_window
FIND_APP = S.find_app
DESKTOP_ACTIVE = S.desktop_active
SIGNATURE = S._signature
DISPATCH = S.dispatch
LAUNCH = S.launch
WHICH = shutil.which
SLEEP = time.sleep
NOW = time.time


# ================================================================ small helpers
def _norm(text) -> str:
    return S.norm(str(text or ""))


def _key_of(text) -> str:
    """A comparable form of an app id or a window class."""
    return _norm(text).replace(" ", "")


def _protected(path: str) -> bool:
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


def _inside_user_space(path: str) -> bool:
    """The home folder and the external drives: never system folders."""
    real = os.path.realpath(path)
    home = os.path.realpath(HOME)
    roots = [home] + ["/media", "/mnt", "/run/media"]
    return any(real == r or real.startswith(r.rstrip("/") + "/") for r in roots)


def _private_path(path: str) -> bool:
    """A path whose name must not be kept: hidden folders, the Trash,
    temporary folders, keys and password databases, protected paths."""
    real = os.path.realpath(path)
    home = os.path.realpath(HOME)
    rel = real[len(home):] if real.startswith(home + "/") else real
    if any(part.startswith(".") for part in rel.split("/") if part):
        return True
    if real.startswith(("/tmp/", "/var/tmp/", "/dev/shm/")) or "/Trash/" in real + "/":
        return True
    if real.lower().endswith(SECRET_EXTENSIONS):
        return True
    return not _inside_user_space(real) or _protected(real)


def _write_private(path: str, data) -> bool:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _join(names: list) -> str:
    """«Firefox», «Firefox and Mail», «Firefox, Mail and Files»."""
    names = [n for n in names if n]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return tr("{first} and {last}").format(first=", ".join(names[:-1]), last=names[-1])


def _lang() -> str:
    return speaking_language() or language()


# ================================================================ .desktop files
def desktop_file(app_id: str) -> str | None:
    for d in S.DESKTOP_ENTRY_DIRS:
        p = os.path.join(d, app_id + ".desktop")
        if os.path.isfile(p):
            return p
    return None


def desktop_info(app_id: str) -> dict:
    """The [Desktop Entry] keys of an app ({} when it is not there)."""
    p = desktop_file(app_id)
    if not p:
        return {}
    info = S._read_desktop(p) or {}
    info = dict(info)
    info["_path"] = p
    return info


DESKTOP_INFO = desktop_info


def kind_of(app_id: str, class_name: str, info: dict) -> str:
    """'terminal', 'password', 'files' or '' (an ordinary app)."""
    ids = {_key_of(app_id), _key_of(class_name), _key_of(app_id.rsplit(".", 1)[-1])}
    categories = (info.get("Categories") or "").split(";")
    keywords = ";".join(v for k, v in info.items() if k.startswith("Keywords")).lower()
    if "TerminalEmulator" in categories or ids & TERMINAL_APPS:
        return "terminal"
    if ids & PASSWORD_APPS or any(w in keywords for w in PASSWORD_KEYWORDS):
        return "password"
    if "FileManager" in categories or ids & FILE_MANAGERS:
        return "files"
    return ""


def is_private_window(w: dict) -> bool:
    """A private or incognito browser window (by its class or its title)."""
    cls = _norm(w.get("class") or w.get("initialClass") or "")
    if "private" in cls or "incognito" in cls:
        return True
    for key in ("title", "initialTitle"):
        if _PRIVATE.search(str(w.get(key) or "")):
            return True
    return False


def _owned_by_user(pid) -> bool:
    try:
        return os.stat("/proc/%d" % int(pid)).st_uid == os.getuid()
    except (OSError, ValueError, TypeError):
        return True                 # unknown (no /proc): not a reason to drop it


def _workspace_of(w: dict, minimized: dict) -> str | None:
    """The workspace name to reopen the window on; a minimized window
    (special:zetamin) goes back to the one it came from."""
    ws = w.get("workspace") or {}
    name = str(ws.get("name") or ws.get("id") or "")
    if name.startswith("special:"):
        name = str((minimized.get(w.get("address")) or {}).get("workspace") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name or ""):
        return None
    return name


# ================================================================ recently-used files
_XBEL_NS = "{http://www.freedesktop.org/standards/desktop-bookmarks}"


def _iso(value) -> float:
    if not value:
        return 0.0
    v = str(value).strip().replace("Z", "+00:00")
    v = re.sub(r"\.\d+", "", v)
    try:
        return datetime.fromisoformat(v).timestamp()
    except ValueError:
        return 0.0


def recent_files(since: float, path: str | None = None) -> list[dict]:
    """Local files of recently-used.xbel used since `since` (seconds), newest
    first: [{"path", "time", "apps"}]. Private entries, missing files and
    paths that must not be kept are left out."""
    path = path or XBEL
    try:
        if os.path.getsize(path) > XBEL_LIMIT:
            return []
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return []
    out = []
    for b in root.iter("bookmark"):
        href = b.get("href") or ""
        u = urlparse(href)
        if u.scheme != "file":
            continue
        p = unquote(u.path)
        if b.find(".//%sprivate" % _XBEL_NS) is not None:
            continue
        apps, when = [], max(_iso(b.get("visited")), _iso(b.get("modified")), _iso(b.get("added")))
        for a in b.iter(_XBEL_NS + "application"):
            apps.append(a.get("name") or "")
            when = max(when, _iso(a.get("modified")))
        if when < since or not os.path.isfile(p) or _private_path(p):
            continue
        out.append({"path": p, "time": when, "apps": apps})
    out.sort(key=lambda d: -d["time"])
    return out


def _in_title(path: str, titles: list[str]) -> bool:
    base = os.path.basename(path)
    if len(base) < 3:
        return False
    b = base.casefold()
    return any(b in t.casefold() for t in titles)


def _user_dirs() -> list[str]:
    """The XDG user folders (Documents, Downloads... in the user's language)."""
    out = []
    conf = os.path.join(HOME, ".config", "user-dirs.dirs")
    try:
        with open(conf, encoding="utf-8") as f:
            for ln in f:
                m = re.match(r'\s*XDG_\w+_DIR="(.+)"', ln)
                if m:
                    out.append(m.group(1).replace("$HOME", HOME))
    except OSError:
        pass
    return out


def folder_from_title(title: str) -> str | None:
    """The folder a file manager window shows, when its title names exactly
    one existing folder: «Documents - Thunar», «/media/usb - Thunar»."""
    name = (title or "").strip()
    if " - " in name:
        name = name.rsplit(" - ", 1)[0].strip()
    if not name:
        return None
    if name == "~" or name.startswith("~/"):
        name = os.path.join(HOME, name[1:].lstrip("/"))
    if name.startswith("/"):
        return name if os.path.isdir(name) and not _private_path(name) else None
    found = set()
    if name == os.path.basename(HOME.rstrip("/")):
        found.add(os.path.realpath(HOME))
    for p in [os.path.join(HOME, name)] + _user_dirs():
        if os.path.basename(p.rstrip("/")) == name and os.path.isdir(p):
            found.add(os.path.realpath(p))
    if len(found) != 1:
        return None
    p = found.pop()
    return None if _private_path(p) else p


# ================================================================ taking a snapshot
def session_start(signature: str | None) -> float:
    """When this Hyprland session began: the signature holds its start time
    (<commit>_<seconds>_<random>), else the age of its folder."""
    if not signature:
        return 0.0
    for part in signature.split("_")[1:]:
        if part.isdigit() and 1_000_000_000 <= int(part) <= 9_999_999_999:
            return float(part)
    try:
        return os.path.getmtime(os.path.join(S.RUNTIME, "hypr", signature))
    except OSError:
        return 0.0


def snapshot(clients: list[dict], since: float = 0.0, minimized: dict | None = None,
             recent: list[dict] | None = None) -> list[dict]:
    """The apps open in `clients` (Hyprland's client list), with the privacy
    rules applied: [{"id", "name", "class", "workspace", "kind", "titles",
    "documents", "folders"}], most recently used first."""
    minimized = minimized or {}
    apps, order = {}, []
    for w in sorted(clients or [], key=lambda c: c.get("focusHistoryID", 1 << 30)):
        if not isinstance(w, dict) or w.get("mapped") is False or not w.get("address"):
            continue
        if is_private_window(w):
            continue
        if w.get("pid") and not _owned_by_user(w.get("pid")):
            continue
        cls = str(w.get("class") or w.get("initialClass") or "")
        if _norm(cls).startswith(OWN_CLASS_PREFIX) and _norm(cls) not in OWN_CLASSES_KEPT:
            continue
        app = APP_OF(w)
        if app is None or app.id in OWN_IDS:
            continue
        entry = apps.get(app.id)
        if entry is None:
            info = DESKTOP_INFO(app.id)
            entry = {"id": app.id, "name": app.name, "class": cls,
                     "workspace": _workspace_of(w, minimized),
                     "kind": kind_of(app.id, cls, info), "titles": [], "documents": [], "folders": []}
            apps[app.id] = entry
            order.append(app.id)
        if entry["kind"] in ("terminal", "password"):
            continue                         # nothing of what these windows show is kept
        title = " ".join(str(w.get("title") or "").split())[:TITLE_LENGTH]
        if title and title not in entry["titles"] and len(entry["titles"]) < MAX_TITLES:
            entry["titles"].append(title)
        if entry["kind"] == "files":
            folder = folder_from_title(w.get("title") or "")
            if folder and folder not in entry["folders"]:
                entry["folders"].append(folder)
    if recent is None:
        recent = recent_files(since) if since else []
    for app_id in order:
        entry = apps[app_id]
        if entry["kind"] or not entry["titles"]:
            continue
        for doc in recent:
            if len(entry["documents"]) >= MAX_DOCUMENTS:
                break
            if doc["path"] not in entry["documents"] and _in_title(doc["path"], entry["titles"]):
                entry["documents"].append(doc["path"])
    return [apps[i] for i in order][:MAX_APPS]


def _minimized_state() -> dict:
    d = _read_json(MINIMIZED)
    return d if isinstance(d, dict) else {}


def load_records() -> list[dict]:
    """The saved records, oldest first (a damaged file counts as empty)."""
    d = _read_json(SESSIONS)
    recs = d.get("records") if isinstance(d, dict) else None
    out = [r for r in (recs or []) if isinstance(r, dict) and isinstance(r.get("apps"), list)
           and isinstance(r.get("saved"), (int, float))]
    out.sort(key=lambda r: r["saved"])
    return out


def guest_active() -> bool:
    """Guest mode (intelligence/guest.py): nothing of a guest's session is
    noted, and the owner's sessions are not told or reopened."""
    try:
        from . import guest
        return guest.active()
    except Exception:  # noqa: BLE001 - without guest mode, there is no guest
        return False


def save(reason: str = "timer", now: float | None = None) -> dict | None:
    """Notes what is open now. None when there is no desktop to look at
    (or in guest mode)."""
    now = NOW() if now is None else now
    if not DESKTOP_ACTIVE() or guest_active():
        return None
    sig = SIGNATURE() or "unknown"
    start = session_start(sig)
    clients = CLIENTS() or []
    apps = snapshot(clients, since=start or now - 86400, minimized=_minimized_state())
    day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    key = "%s|%s" % (sig, day)
    records = load_records()
    old = next((r for r in records if r.get("key") == key), None)
    if old is not None and old.get("apps") == apps and reason == "timer":
        return old                           # nothing changed: nothing written
    if old is None and not apps and reason == "timer":
        return None                          # an empty desktop at the start of a session
    rec = {"key": key, "session": sig, "day": day, "started": start, "saved": round(now, 1),
           "reason": reason, "apps": apps}
    records = [r for r in records if r.get("key") != key] + [rec]
    records = records[-MAX_RECORDS:]
    _write_private(SESSIONS, {"version": 1, "records": records})
    return rec


# ================================================================ choosing a record
def previous(now: float | None = None) -> dict | None:
    """The record to reopen: the newest one of an earlier session; without
    one (the same session goes on, it was only suspended), the newest."""
    records = load_records()
    if not records:
        return None
    current = SIGNATURE() if DESKTOP_ACTIVE() else None
    earlier = [r for r in records if r.get("session") != current]
    return (earlier or records)[-1]


def of_day(day_offset: int = -1, now: float | None = None) -> dict | None:
    """The newest record of yesterday (day_offset=-1) or another day."""
    now = NOW() if now is None else now
    day = (datetime.fromtimestamp(now) + timedelta(days=day_offset)).strftime("%Y-%m-%d")
    found = [r for r in load_records() if r.get("day") == day]
    return found[-1] if found else None


# ================================================================ telling
def _app_detail(app: dict) -> str:
    docs = [os.path.basename(p) for p in app.get("documents") or []]
    docs += [os.path.basename(p.rstrip("/")) or p for p in app.get("folders") or []]
    if docs:
        shown = docs[:3]
        more = len(docs) - len(shown)
        text = ", ".join(shown)
        if more:
            text += " " + ntr("(and {n} more)", "(and {n} more)", more).format(n=more)
        return text
    titles = app.get("titles") or []
    if titles and titles[0] != app.get("name"):
        return "“%s”" % titles[0]
    return ""


def describe(rec: dict | None, yesterday: bool = False, now: float | None = None) -> str:
    """«What was I doing (yesterday)?»: the apps and documents of a record."""
    if rec is None:
        return tr("I didn't note anything for yesterday.") if yesterday else \
            tr("I don't have a saved session yet: I note the open apps when you log out, "
               "shut down or suspend, and every 10 minutes.")
    apps = rec.get("apps") or []
    when = time.strftime("%H:%M", time.localtime(rec.get("saved") or 0))
    if not apps:
        return tr("At {time} no apps were open.").format(time=when)
    now = NOW() if now is None else now
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    yday = (datetime.fromtimestamp(now) - timedelta(days=1)).strftime("%Y-%m-%d")
    if rec.get("day") == today:
        head = tr("Today at {time} you had open:")
    elif rec.get("day") == yday:
        head = tr("Yesterday at {time} you had open:")
    else:
        head = tr("On {day} at {time} you had open:")
    lines = [head.format(time=when, day=rec.get("day") or "")]
    for app in apps[:8]:
        detail = _app_detail(app)
        ws = app.get("workspace")
        line = "• " + (app.get("name") or app.get("id") or "?")
        if ws:
            line += " " + tr("(workspace {n})").format(n=ws)
        if detail:
            line += ": " + detail
        lines.append(line)
    if len(apps) > 8:
        lines.append(ntr("(and {n} more app)", "(and {n} more apps)", len(apps) - 8).format(n=len(apps) - 8))
    lines.append(tr("Say “pick up where I left off” and I'll reopen them."))
    return "\n".join(lines)


def _open_ids(clients) -> dict:
    """The apps open now: {app id: [window titles]}."""
    out = {}
    for w in clients or []:
        a = APP_OF(w)
        if a is not None:
            out.setdefault(a.id, []).append(str(w.get("title") or ""))
    return out


def summary(now: float | None = None) -> str | None:
    """One sentence for the greeting of the first login of the day (W3-A):
    «Last time you had Firefox, Text Editor and Files open.» None when there
    is nothing to offer (no record, nothing was open, or it is all open)."""
    rec = previous(now)
    if rec is None:
        return None
    open_now = _open_ids(CLIENTS() if DESKTOP_ACTIVE() else [])
    names = [a.get("name") or a.get("id") for a in rec.get("apps") or [] if a.get("id") not in open_now]
    if not names:
        return None
    docs = sum(len(a.get("documents") or []) for a in rec.get("apps") or [] if a.get("id") not in open_now)
    if len(names) > 4:
        names = names[:3] + [ntr("{n} more app", "{n} more apps", len(names) - 3).format(n=len(names) - 3)]
    text = tr("Last time you had {apps} open.").format(apps=_join(names))
    if docs:
        text += " " + ntr("With {n} document.", "With {n} documents.", docs).format(n=docs)
    return text


# ================================================================ reopening
_FIELD = re.compile(r"%%|%[a-zA-Z]")


def expand_exec(exec_line: str, files=(), name: str = "", icon: str = "", desktop: str = "") \
        -> tuple[list[list[str]], bool]:
    """The command lines that open `files` with an app, from its .desktop
    Exec (field codes of the Desktop Entry specification): %F/%U take all the
    files, %f/%u one per launch. Returns (argv list, whether the files were
    handed over); an app without a file field code is started alone."""
    try:
        tokens = shlex.split(exec_line or "")
    except ValueError:
        return [], False
    if not tokens:
        return [], False
    files = [str(f) for f in files]
    multi = any(t in ("%F", "%U") for t in tokens)
    single = any(re.search(r"%[fu]", t) for t in tokens)

    def build(these):
        out = []
        for t in tokens:
            if t in ("%F", "%U"):
                out.extend(these)
                continue
            if t in ("%f", "%u"):
                out.extend(these[:1])
                continue
            if t == "%i":
                if icon:
                    out += ["--icon", icon]
                continue
            t = _FIELD.sub(lambda m: {"%%": "%", "%c": name, "%k": desktop,
                                      "%f": these[0] if these else "",
                                      "%u": these[0] if these else ""}.get(m.group(0), ""), t)
            if t:
                out.append(t)
        return out

    if not files:
        return [build([])], True
    if multi:
        return [build(files)], True
    if single:
        return [build([f]) for f in files], True
    return [build([])], False


def plan(rec: dict, open_now: dict) -> dict:
    """What restore() will do, without doing it: {"launch": [{"id", "name",
    "workspace", "argvs", "extra_files", "documents", "folders"}], "already":
    [names], "missing": [names]}. open_now: {app id: [window titles]} of the
    apps open now; an open app only gets the documents and folders none of
    its windows shows. extra_files: files for an app that takes none on its
    command line (opened with their default app instead)."""
    out = {"launch": [], "already": [], "missing": []}
    for app in rec.get("apps") or []:
        app_id, name = app.get("id") or "", app.get("name") or app.get("id") or "?"
        docs = [p for p in app.get("documents") or [] if os.path.isfile(p) and not _private_path(p)]
        folders = [p for p in app.get("folders") or [] if os.path.isdir(p) and not _private_path(p)]
        if app_id in open_now:
            titles = open_now[app_id]
            docs = [p for p in docs if not _in_title(p, titles)]
            folders = [p for p in folders if not _in_title(p.rstrip("/"), titles)]
            if not docs and not folders:
                out["already"].append(name)
                continue
        info = DESKTOP_INFO(app_id)
        if not info.get("Exec"):
            out["missing"].append(name)
            continue
        files = docs + folders
        argvs, handed = expand_exec(info["Exec"], files, name, info.get("Icon", ""), info.get("_path", ""))
        argvs = [a for a in argvs if a]
        if not argvs or not WHICH(argvs[0][0]):
            out["missing"].append(name)
            continue
        out["launch"].append({"id": app_id, "name": name,
                              "workspace": app.get("workspace"), "argvs": argvs,
                              "extra_files": [] if handed else files,
                              "documents": len(docs), "folders": len(folders)})
    return out


def _move(address: str, workspace: str) -> bool:
    return DISPATCH('hl.dsp.window.move({ workspace = "%s", follow = false, window = "address:%s" })'
                    % (workspace, address))


def restore(rec: dict | None = None, wait: float | None = None) -> dict:
    """Reopens the apps of `rec` (default: previous()) that are not open,
    with their documents and folders, each on its workspace. Returns
    {"record", "opened": [{"name", "documents", "folders"}], "already": [names],
    "failed": [names]}."""
    rec = rec if rec is not None else previous()
    result = {"record": rec, "opened": [], "already": [], "failed": []}
    if rec is None:
        return result
    clients = CLIENTS() or []
    before = {w.get("address") for w in clients}
    p = plan(rec, _open_ids(clients))
    result["already"], result["failed"] = p["already"], list(p["missing"])
    pending = {}
    for item in p["launch"]:
        try:
            for argv in item["argvs"]:
                LAUNCH(argv)
            for f in item["extra_files"]:
                LAUNCH(["gio", "open", f])
        except OSError:
            result["failed"].append(item["name"])
            continue
        result["opened"].append({"name": item["name"], "documents": item["documents"],
                                 "folders": item["folders"]})
        pending[item["id"]] = item["workspace"]
    # each new window goes to its workspace as it appears
    if pending and DESKTOP_ACTIVE():
        deadline = time.monotonic() + (WAIT if wait is None else wait)
        seen, moved = set(), set()
        while time.monotonic() < deadline:
            for w in CLIENTS() or []:
                addr = w.get("address")
                if not addr or addr in before or addr in moved:
                    continue
                app = APP_OF(w)
                if app is None or app.id not in pending:
                    continue
                ws = pending[app.id]
                here = str((w.get("workspace") or {}).get("name") or "")
                if ws and here != ws:
                    _move(addr, ws)
                moved.add(addr)
                seen.add(app.id)
            if seen >= set(pending):
                break
            SLEEP(0.4)
    return result


def tell_restore(result: dict) -> tuple[bool, str]:
    """(ok, what to say) after restore()."""
    rec = result.get("record")
    if rec is None:
        return False, tr("I don't have a saved session yet: I note the open apps when you log out, "
                         "shut down or suspend, and every 10 minutes.")
    if not rec.get("apps"):
        return True, tr("Last time no apps were open, so there is nothing to reopen.")
    parts = []
    opened = result.get("opened") or []
    if opened:
        names = []
        for o in opened:
            n = o["name"]
            if o.get("documents"):
                n += " " + ntr("({n} document)", "({n} documents)", o["documents"]).format(n=o["documents"])
            if o.get("folders"):
                n += " " + ntr("({n} folder)", "({n} folders)", o["folders"]).format(n=o["folders"])
            names.append(n)
        parts.append(tr("I reopened {apps}.").format(apps=_join(names)))
    if result.get("already"):
        n = len(result["already"])
        parts.append(ntr("Already open: {apps}.", "Already open: {apps}.", n).format(apps=_join(result["already"])))
    if result.get("failed"):
        n = len(result["failed"])
        parts.append(ntr("I couldn't reopen {apps}: it isn't installed any more.",
                         "I couldn't reopen {apps}: they aren't installed any more.", n).format(
            apps=_join(result["failed"])))
    if not opened and not result.get("failed"):
        return True, tr("Everything you had open is still open.")
    return bool(opened) or not result.get("failed"), " ".join(parts)


# ================================================================ scenes
STEP_CAPABILITIES = {"do_not_disturb", "notification_sound", "set_volume", "set_brightness",
                     "set_theme", "night_light", "night_light_schedule", "set_power_mode",
                     "set_wallpaper", "set_accent_color", "set_text_size", "set_lock_delay",
                     "set_screen_off_delay", "wifi_on", "wifi_off", "bluetooth_on", "bluetooth_off",
                     "go_to_workspace", "show_hidden_files", "natural_scrolling", "set_pointer_speed"}
# a switch said in a list («night light») means «on», not «toggle»
SWITCHES = {"do_not_disturb", "notification_sound", "night_light", "show_hidden_files"}


def scene_key(name) -> str:
    t = _norm(name).strip(" .,:;!?")
    t = re.sub(_W["name_strip"], "", t).strip()
    t = re.sub(_W["name_strip"], "", t).strip()
    return t


def _scene_store() -> dict:
    d = _read_json(SCENES)
    if not isinstance(d, dict):
        d = {}
    scenes = d.get("scenes") if isinstance(d.get("scenes"), list) else []
    removed = d.get("removed_ready") if isinstance(d.get("removed_ready"), list) else []
    return {"version": 1, "scenes": [s for s in scenes if isinstance(s, dict) and s.get("name")],
            "removed_ready": [str(x) for x in removed]}


def _said(step: dict) -> str:
    said = step.get("said")
    if isinstance(said, dict):
        return said.get(_lang()) or said.get("en") or ""
    return str(said or "")


def _ready(item: dict) -> dict:
    names = [str(n) for n in item.get("names") or []]
    shown = item.get("name") or {}
    return {"name": shown.get(_lang()) or shown.get("en") or item["id"], "names": names,
            "ready": item["id"],
            "apps": list(item.get("apps") or []),
            "steps": [{"capability": s["capability"], "arguments": dict(s.get("arguments") or {}),
                       "said": _said(s)} for s in item.get("steps") or []]}


def scenes() -> list[dict]:
    """The user's scenes, then the ready ones not replaced or deleted."""
    store = _scene_store()
    out = [dict(s) for s in store["scenes"]]
    taken = {scene_key(s["name"]) for s in out}
    for item in _W["ready_scenes"]:
        if item["id"] in store["removed_ready"]:
            continue
        r = _ready(item)
        if any(scene_key(n) in taken for n in r["names"]):
            continue
        out.append(r)
    return out


def find_scene(name) -> dict | None:
    key = scene_key(name)
    if not key:
        return None
    for s in scenes():
        if scene_key(s["name"]) == key or any(scene_key(n) == key for n in s.get("names") or []):
            return s
    return None


def _step_of(item: str):
    """A setting said in a scene's list -> (capability, arguments) or None."""
    t = _norm(item).strip(" .,:;!?")
    for sw in _W["step_words"]:
        if re.fullmatch(sw["pattern"], t):
            return sw["capability"], dict(sw["arguments"])
    from .agent.understanding import understanding
    try:
        found = understanding(item)
    except Exception:  # noqa: BLE001 - an item that breaks the rules is just not a setting
        found = None
    if not found or len(found) != 1:
        return None
    name, args = found[0]
    if name not in STEP_CAPABILITIES:
        return None
    args = dict(args)
    if name in SWITCHES and "on" not in args:
        args["on"] = True
    return name, args


def parse_items(text: str) -> dict:
    """«firefox, libreoffice and do not disturb» -> {"apps": [...], "steps":
    [{"capability", "arguments", "said"}], "unknown": [...]}."""
    out = {"apps": [], "steps": [], "unknown": []}
    for raw in re.split(_W["separators"], (text or "").strip(" .!?")):
        item = raw.strip(" .,;:!?«»\"'“”")
        if not item:
            continue
        step = _step_of(item)
        if step:
            if not any(s["capability"] == step[0] for s in out["steps"]):
                out["steps"].append({"capability": step[0], "arguments": step[1], "said": item})
            continue
        name = re.sub(_W["item_lead"], "", _norm(item)).strip() or _norm(item)
        app = FIND_APP(name)
        if app is None and name != _norm(item):
            name = _norm(item)
            app = FIND_APP(name)
        if app is not None:
            if name not in out["apps"]:
                out["apps"].append(name)
        else:
            out["unknown"].append(item)
    return out


def put_scene(name: str, scene: dict | None) -> dict | None:
    """Writes a scene (None deletes it); returns what was there before (the
    user's scene or the ready one it replaced, None if there was none)."""
    key = scene_key(name)
    before = find_scene(name)
    store = _scene_store()
    store["scenes"] = [s for s in store["scenes"] if scene_key(s["name"]) != key]
    ready_ids = [item["id"] for item in _W["ready_scenes"]
                 if any(scene_key(n) == key for n in item.get("names") or [])]
    if scene is None:
        for rid in ready_ids:
            if rid not in store["removed_ready"]:
                store["removed_ready"].append(rid)
    elif scene.get("ready"):
        store["removed_ready"] = [r for r in store["removed_ready"] if r != scene["ready"]]
    else:
        s = {"name": scene.get("name") or name, "apps": list(scene.get("apps") or []),
             "steps": list(scene.get("steps") or []), "created": scene.get("created") or round(NOW())}
        store["scenes"].append(s)
    _write_private(SCENES, store)
    return before


def scene_calls(scene: dict) -> list[tuple[str, dict]]:
    """The capability calls of a scene, in order: the settings first (Do Not
    Disturb before the apps appear), then the apps."""
    calls = []
    for st in scene.get("steps") or []:
        if isinstance(st, dict) and st.get("capability") in STEP_CAPABILITIES:
            calls.append((st["capability"], dict(st.get("arguments") or {})))
    for app in scene.get("apps") or []:
        if isinstance(app, str) and app.strip():
            calls.append(("open_application", {"app": app.strip()}))
    return calls


def _app_label(word: str) -> str:
    a = FIND_APP(word)
    return a.name if a is not None else word


def describe_scene(scene: dict) -> str:
    parts = [st.get("said") or st.get("capability") for st in scene.get("steps") or []]
    parts += [_app_label(a) for a in scene.get("apps") or []]
    return "%s: %s" % (scene.get("name"), ", ".join(p for p in parts if p) or tr("(nothing)"))


def describe_scenes() -> str:
    found = scenes()
    if not found:
        return tr("You have no scenes. Say for example “create a scene work with firefox and do not disturb”.")
    lines = [ntr("You have {n} scene:", "You have {n} scenes:", len(found)).format(n=len(found))]
    lines += ["• " + describe_scene(s) for s in found]
    return "\n".join(lines)


# ================================================================ command line
def cli(argv: list[str]) -> int:
    """`/usr/libexec/zeta-resume save [REASON]` and `show`."""
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: zeta-resume save [logout|suspend|shutdown|restart|timer] | show | scenes")
        return 0 if argv else 2
    if argv[0] == "save":
        reason = argv[1] if len(argv) > 1 else "timer"
        if reason not in ("logout", "suspend", "shutdown", "restart", "timer"):
            reason = "timer"
        try:
            save(reason)
        except Exception:  # noqa: BLE001 - a failed note must never hold up a log out
            return 1
        return 0
    if argv[0] == "show":
        print(describe(previous()))
        return 0
    if argv[0] == "scenes":
        print(describe_scenes())
        return 0
    print("zeta-resume: unknown command %s" % argv[0], file=sys.stderr)
    return 2
