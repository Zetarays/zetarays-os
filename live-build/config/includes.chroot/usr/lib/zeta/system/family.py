# SPDX-License-Identifier: GPL-3.0-or-later
"""Parental controls (5.0): the rules and the arithmetic, without side effects.

An administrator sets them for a STANDARD account in Settings › Users
(ui/family_dialog.py), through /usr/libexec/zeta-family with pkexec:

  allowed hours    one window per day of the week ("15:00"-"19:00"; a day
                   that is missing is a day without the computer; no
                   windows at all = any time);
  daily limit      minutes per day of logged-in time (0 = no limit);
  blocked apps     desktop entries hidden for the child and their program
                   file closed to that account (a POSIX ACL entry);
  app time limits  minutes per day an app may be in front (6.0);
  web filter       the child's DNS questions go to a family DNS service
                   (nftables, matched by the user id of the program asking);
                   while any filter is on, Firefox's own secure DNS (DNS
                   over HTTPS) is off and locked for everybody (a system
                   policy: Firefox has no per-account policies).

Files:
  /etc/zeta/family.json                  the rules (root, 0644)
  /var/lib/zeta/family/<user>.json       today's logged-in time (root, 0644)
  /var/lib/zeta/family/acl.json          the files closed to each child
  /etc/nftables.d/zeta-family.nft        the web filter
  /etc/firefox/policies/policies.json    Firefox's policies while a filter is on
  /var/lib/zeta/family/firefox.json      whether that file is ours
  /usr/share/pam-configs/zeta-family     the PAM profile (pam-auth-update)

Enforcement (the helper): at login PAM's account step asks the helper, which
refuses outside the allowed hours or with no time left; at session start
it schedules one transient root timer that warns five minutes and one
minute before the end and then logs the child out (loginctl terminate-user).
Members of the group "zeta-family" are the controlled accounts: the PAM
lines skip everybody else before starting anything.

App time limits count the time the app is in front, from the child's screen
time (system/screentime.py): the recorder that already runs in the session
checks the limit when a limited app gets the focus and keeps one timer only
while it stays in front; at the end the app's windows close, with a warning
five minutes and one minute before (the same steps as the logout).

Everything here is pure (tested in tools/tests/test_family.py) except
load()/save helpers that only read and write the files above.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import shlex

from system import load_json

CONF = "/etc/zeta/family.json"
STATE_DIR = "/var/lib/zeta/family"
NFT_FILE = "/etc/nftables.d/zeta-family.nft"
PAM_PROFILE = "/usr/share/pam-configs/zeta-family"
APT_HOOK = "/etc/apt/apt.conf.d/80zeta-family"
GROUP = "zeta-family"
HELPER = "/usr/libexec/zeta-family"
APPS_DIRS = ("/usr/share/applications", "/usr/local/share/applications",
             "/var/lib/flatpak/exports/share/applications")
# Firefox reads this system file in place of its distribution policies
# (/usr/lib/firefox-esr/distribution, the start page): ours is a copy of
# those plus DNS over HTTPS turned off and locked.
FIREFOX_POLICIES = "/etc/firefox/policies/policies.json"
FIREFOX_DIST = "/usr/lib/firefox-esr/distribution/policies.json"
DOH_OFF = {"Enabled": False, "Locked": True}

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_LIMIT = 24 * 60
GRACE = 5 * 60            # rules changed while the child is logged in: five minutes to finish
MIN_LOGIN = 60            # less than a minute left: no new login

# Family DNS services (their published addresses, checked on their own pages
# on 8 Dec 2026). All three answer on IPv4 and IPv6, so both can be redirected.
DNS = {
    "cloudflare": {"name": "Cloudflare for Families", "v4": "1.1.1.3", "v6": "2606:4700:4700::1113"},
    "adguard": {"name": "AdGuard DNS Family", "v4": "94.140.14.15", "v6": "2a10:50c0::bad1:ff"},
    "cleanbrowsing": {"name": "CleanBrowsing Family", "v4": "185.228.168.168", "v6": "2a0d:2a00:1::"},
}

# Programs that are never closed to anyone: shells and interpreters (the
# desktop and many apps need them), the session itself, Settings, ZETA.
NEVER = {"sh", "bash", "dash", "zsh", "env", "perl", "flatpak", "hyprland", "Hyprland", "waybar",
         "sudo", "pkexec", "systemctl", "loginctl", "dbus-daemon", "dbus-launch", "gio", "xdg-open",
         "java", "node", "gjs", "mono", "wine", "zeta", "zeta-core", "zeta-session",
         "zeta-desktop-session", "zeta-settings", "zeta-desktop", "zeta-launcher", "hyprlock"}
INTERPRETERS = {"perl", "sh", "bash", "dash", "gjs", "node", "nodejs", "java", "mono"}
ALLOWED_ROOTS = ("/usr/bin/", "/usr/games/", "/usr/lib/", "/usr/libexec/", "/usr/local/bin/",
                 "/usr/share/", "/opt/", "/var/lib/flatpak/app/")

PAM_PROFILE_TEXT = """\
Name: ZETA RAYS parental controls (allowed hours and daily time of child accounts)
Default: no
Priority: 0
Account-Type: Additional
Account:
	[success=1 default=ignore]	pam_succeed_if.so quiet user notingroup zeta-family
	required	pam_exec.so quiet stdout /usr/libexec/zeta-family pam
Session-Type: Additional
Session-Interactive-Only: yes
Session:
	[success=1 default=ignore]	pam_succeed_if.so quiet user notingroup zeta-family
	optional	pam_exec.so quiet /usr/libexec/zeta-family pam
"""

APT_HOOK_TEXT = """\
// ZETA RAYS parental controls: an update replaces program files, and a new
// file is open to everybody again. Close the blocked apps again afterwards,
// and rebuild Firefox's policies from its new distribution ones. Written by
// /usr/libexec/zeta-family, removed when no app is blocked and no filter is on.
DPkg::Post-Invoke { "if [ -x /usr/libexec/zeta-family ]; then /usr/libexec/zeta-family reapply >/dev/null 2>&1 || true; fi"; };
"""


# ================================================================ rules
def minutes_of(text) -> int:
    """"15:30" -> 930; "24:00" -> 1440. ValueError when it is not a time."""
    h, _, m = str(text).strip().partition(":")
    if not (h.isdigit() and m.isdigit() and len(m) == 2 and 1 <= len(h) <= 2):
        raise ValueError("time")
    v = int(h) * 60 + int(m)
    if int(m) >= 60 or v > 1440:
        raise ValueError("time")
    return v


def hm(minutes: int) -> str:
    return "%02d:%02d" % divmod(int(minutes), 60)


def clean_rules(raw) -> dict:
    """The rules of one child, checked and normalized. ValueError(key) on a
    bad value: "hours", "limit", "apps", "app_limits", "dns". A blocked app
    has no time limit."""
    if not isinstance(raw, dict):
        raise ValueError("rules")
    hours = {}
    for day, span in (raw.get("hours") or {}).items():
        if day not in DAYS or not isinstance(span, (list, tuple)) or len(span) != 2:
            raise ValueError("hours")
        try:
            a, b = minutes_of(span[0]), minutes_of(span[1])
        except ValueError:
            raise ValueError("hours") from None
        if a >= b:
            raise ValueError("hours")
        hours[day] = [hm(a), hm(b)]
    try:
        limit = int(raw.get("limit_minutes") or 0)
    except (TypeError, ValueError):
        raise ValueError("limit") from None
    if not 0 <= limit <= MAX_LIMIT:
        raise ValueError("limit")
    apps = raw.get("apps") or []
    if not isinstance(apps, list) or not all(isinstance(a, str) and valid_app_id(a) for a in apps):
        raise ValueError("apps")
    dns = raw.get("dns") or ""
    if dns and dns not in DNS:
        raise ValueError("dns")
    return {"hours": {d: hours[d] for d in DAYS if d in hours}, "limit_minutes": limit,
            "apps": sorted(set(apps)), "app_limits": _clean_app_limits(raw.get("app_limits"), apps),
            "dns": dns}


def _clean_app_limits(raw, blocked) -> dict:
    """{app id: minutes (1 to MAX_LIMIT)}, without the blocked apps."""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("app_limits")
    out = {}
    for app_id, minutes in raw.items():
        if not (isinstance(app_id, str) and valid_app_id(app_id)) or isinstance(minutes, bool) or \
                not isinstance(minutes, int) or not 1 <= minutes <= MAX_LIMIT:
            raise ValueError("app_limits")
        if app_id not in blocked:
            out[app_id] = minutes
    return dict(sorted(out.items()))


def valid_app_id(app_id: str) -> bool:
    return bool(app_id) and len(app_id) <= 200 and "/" not in app_id and not app_id.startswith(".") \
        and all(c.isalnum() or c in "._-+" for c in app_id)


def is_empty(rules: dict) -> bool:
    return not (rules.get("hours") or rules.get("limit_minutes") or rules.get("apps") or
                rules.get("app_limits") or rules.get("dns"))


def load(path: str | None = None) -> dict:
    """{"version": 1, "users": {name: rules}}; a damaged or missing file is empty."""
    data = load_json(path or CONF)
    users = {}
    for name, rules in (data.get("users") or {}).items() if isinstance(data, dict) else ():
        try:
            users[str(name)] = clean_rules(rules)
        except ValueError:
            continue
    return {"version": 1, "users": users}


def dump(conf: dict) -> str:
    return json.dumps({"version": 1, "users": conf.get("users") or {}}, indent=2, sort_keys=True,
                      ensure_ascii=False) + "\n"


# ================================================================ hours
def _window(rules, day: _dt.date):
    span = (rules.get("hours") or {}).get(DAYS[day.weekday()])
    if not span:
        return None
    midnight = _dt.datetime.combine(day, _dt.time())
    return (midnight + _dt.timedelta(minutes=minutes_of(span[0])),
            midnight + _dt.timedelta(minutes=minutes_of(span[1])))


def hours_state(rules: dict, now: _dt.datetime):
    """("free", None) without allowed hours; ("in", end) inside a window
    (a window that ends at 24:00 runs on into a next-day window starting at
    00:00); ("out", next start or None) outside."""
    if not rules.get("hours"):
        return "free", None
    w = _window(rules, now.date())
    if w and w[0] <= now < w[1]:
        end, day = w[1], now.date()
        for _ in range(7):
            day = day + _dt.timedelta(days=1)
            nxt = _window(rules, day)
            if nxt and end == nxt[0]:
                end = nxt[1]
            else:
                break
        return "in", end
    for i in range(0, 8):
        day = now.date() + _dt.timedelta(days=i)
        w = _window(rules, day)
        if w and w[0] > now:
            return "out", w[0]
    return "out", None


# ================================================================ logged-in time
def new_state(day: str) -> dict:
    return {"day": day, "used": 0, "open": None, "seen": None, "warned": {}}


def _midnight(now: _dt.datetime) -> float:
    return _dt.datetime.combine(now.date(), _dt.time()).timestamp()


def roll(state: dict, now: _dt.datetime) -> dict:
    """A new day: the time used starts again from zero (an open session
    counts from midnight)."""
    st = dict(new_state(now.date().isoformat()), **(state or {}))
    st.pop("sessions", None)
    today = now.date().isoformat()
    if st["day"] != today:
        st["day"], st["used"], st["warned"] = today, 0, {}
        if st["open"] is not None:
            st["open"] = max(st["open"], _midnight(now))
    return st


def _close_stale(st: dict, now: _dt.datetime) -> None:
    """An interval left open by a crash or a power cut ends when it was last seen."""
    if st["open"] is not None:
        seen = st["seen"] if st["seen"] is not None else st["open"]
        st["used"] += max(0, min(seen, now.timestamp()) - max(st["open"], _midnight(now)))
    st["open"] = None


def on_open(state: dict, now: _dt.datetime, others_alive: bool) -> dict:
    """A session of the child begins. `others_alive`: logind has another
    session of the account; without one, an interval still open is stale."""
    st = roll(state, now)
    if not others_alive:
        _close_stale(st, now)
    if st["open"] is None:
        st["open"] = now.timestamp()
    st["seen"] = now.timestamp()
    return st


def on_close(state: dict, now: _dt.datetime, others_alive: bool) -> dict:
    """A session ends; the interval closes with the last one."""
    st = roll(state, now)
    st["seen"] = now.timestamp()
    if not others_alive and st["open"] is not None:
        st["used"] += max(0, now.timestamp() - st["open"])
        st["open"] = None
    return st


def touch(state: dict, now: _dt.datetime, logged_in: bool = True) -> dict:
    """The guard looked: still logged in (seen now), or gone without a close."""
    st = roll(state, now)
    if not logged_in:
        _close_stale(st, now)
    elif st["open"] is not None:
        st["seen"] = now.timestamp()
    return st


def used_today(state: dict, now: _dt.datetime) -> int:
    st = roll(state, now)
    extra = max(0, now.timestamp() - st["open"]) if st["open"] is not None else 0
    return int(st["used"] + extra)


def remaining(rules: dict, state: dict, now: _dt.datetime):
    """Seconds left today under the daily limit, None without a limit."""
    limit = int(rules.get("limit_minutes") or 0)
    if not limit:
        return None
    return max(0, limit * 60 - used_today(state, now))


def deadline(rules: dict, state: dict, now: _dt.datetime):
    """When the child must be logged out (a datetime), None for never."""
    ends = []
    kind, end = hours_state(rules, now)
    if kind == "in":
        ends.append(end)
    elif kind == "out":
        ends.append(now)
    left = remaining(rules, state, now)
    if left is not None:
        ends.append(now + _dt.timedelta(seconds=left))
    return min(ends) if ends else None


def login_check(rules: dict, state: dict, now: _dt.datetime):
    """(allowed, reason, next start): reason "hours" or "limit" when refused."""
    kind, nxt = hours_state(rules, now)
    if kind == "out":
        return False, "hours", nxt
    left = remaining(rules, state, now)
    if left is not None and left < MIN_LOGIN:
        return False, "limit", None
    return True, "", None


def step(now: _dt.datetime, end: _dt.datetime, warned=()):
    """(action, next check) for the guard timer: action is "logout",
    "warn5", "warn1" or None; the next check is a datetime or None."""
    left = (end - now).total_seconds()
    if left <= 5:
        return "logout", None
    if left <= 65:
        return (None if "1" in warned else "warn1"), end
    if left <= 305:
        return (None if "5" in warned else "warn5"), end - _dt.timedelta(seconds=60)
    return None, end - _dt.timedelta(seconds=300)


# ================================================================ web filter
def nft_rules(entries) -> str:
    """The nftables file for [(uid, user, provider)]. Loaded alone or from
    /etc/nftables.conf (its include), it replaces only its own table."""
    lines = ["# ZETA RAYS: family web filter (Settings › Users › Parental controls).",
             "# Written by /usr/libexec/zeta-family: changes made here are lost.",
             "# The DNS questions of the listed accounts go to a family DNS service;",
             "# private DNS (DNS over TLS, port 853) is refused for them.",
             "table inet zeta_family",
             "delete table inet zeta_family"]
    entries = [(int(uid), user, p) for uid, user, p in entries if p in DNS]
    if not entries:
        return "\n".join(lines) + "\n"
    lines += ["table inet zeta_family {", "    chain dns {",
              "        type nat hook output priority -100; policy accept;"]
    for uid, user, p in entries:
        d = DNS[p]
        note = "%s: %s" % (user, d["name"])
        lines.append('        meta skuid %d meta nfproto ipv4 meta l4proto { tcp, udp } th dport 53 '
                     'dnat ip to %s comment "%s"' % (uid, d["v4"], note))
        lines.append('        meta skuid %d meta nfproto ipv6 meta l4proto { tcp, udp } th dport 53 '
                     'dnat ip6 to %s comment "%s"' % (uid, d["v6"], note))
    lines += ["    }", "    chain private_dns {",
              "        type filter hook output priority filter; policy accept;"]
    for uid, user, p in entries:
        lines.append('        meta skuid %d tcp dport 853 reject comment "%s: no private DNS"' % (uid, user))
    lines += ["    }", "}"]
    return "\n".join(lines) + "\n"


def filter_on(conf: dict) -> bool:
    """Some account has the web filter."""
    return any(r.get("dns") for r in (conf.get("users") or {}).values())


def firefox_policies(dist, current, on: bool, state: dict):
    """(policies to write or None to delete the file, new state) for
    FIREFOX_POLICIES. `dist`: Firefox's distribution policies; `current`:
    the system file now (None when missing); `state`: {"ours": the file is
    ours, "saved": the administrator's own DNSOverHTTPS, put back later}.

    Firefox has no per-account policies, so while a filter is on secure DNS
    is off for every account: with it on, a child's browser would send its
    questions over HTTPS to a public resolver and skip the filter. A file
    the administrator wrote keeps everything else."""
    ours = bool(state.get("ours")) or current is None
    if on:
        source = dist if ours else current
        data = json.loads(json.dumps(source)) if isinstance(source, dict) else {}
        policies = data.get("policies") if isinstance(data.get("policies"), dict) else {}
        saved = None if ours else state.get("saved", policies.get("DNSOverHTTPS"))
        data["policies"] = dict(policies, DNSOverHTTPS=dict(DOH_OFF))
        return data, {"ours": ours, "saved": saved}
    if ours:
        return None, {}
    data = json.loads(json.dumps(current))
    policies = data.get("policies") if isinstance(data.get("policies"), dict) else {}
    if policies.get("DNSOverHTTPS") == DOH_OFF:
        del policies["DNSOverHTTPS"]
        if state.get("saved") is not None:
            policies["DNSOverHTTPS"] = state["saved"]
    return data, {}


def resolver_note(resolv_conf_text: str) -> str:
    """"" when the filter can work; "resolved" when the system resolver
    (systemd-resolved, 127.0.0.53) asks in place of the programs, so the
    user id of the child is not on the packets."""
    for line in (resolv_conf_text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver" and parts[1] == "127.0.0.53":
            return "resolved"
    return ""


# ================================================================ blocked apps
def _desktop_fields(text: str) -> dict:
    out, inside = {}, False
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("["):
            inside = s == "[Desktop Entry]"
            continue
        if inside and "=" in s and not s.startswith("#"):
            k, _, v = s.partition("=")
            out.setdefault(k.strip(), v.strip())
    return out


def _interpreter(name: str) -> bool:
    """python3, python3.13, perl, sh...: the program to close is the script."""
    return name in INTERPRETERS or (name.startswith("python") and
                                    all(c.isdigit() or c == "." for c in name[6:]))


def entry_targets(desktop_text: str, which, realpath=os.path.realpath, exists=os.path.exists):
    """The files to close for one desktop entry: the program its Exec runs
    (symlinks resolved), the script an interpreter runs, or the whole folder
    of a system Flatpak app. [] when it cannot be done reliably."""
    f = _desktop_fields(desktop_text)
    flatpak = f.get("X-Flatpak", "")
    try:
        argv = [a for a in shlex.split(f.get("Exec", "")) if not (a.startswith("%") and len(a) == 2)]
    except ValueError:
        return []
    while argv and (argv[0] == "env" or ("=" in argv[0] and not argv[0].startswith("/"))):
        argv = argv[1:]
    if not argv:
        return []
    if os.path.basename(argv[0]) == "flatpak" or flatpak:
        if not flatpak:
            rest = [a for a in argv[argv.index("run") + 1:] if not a.startswith("-")] if "run" in argv else []
            flatpak = rest[0] if rest else ""
        if not valid_app_id(flatpak):
            return []
        path = "/var/lib/flatpak/app/" + flatpak
        return [path] if exists(path) else []
    prog = argv[0] if argv[0].startswith("/") else (which(argv[0]) or "")
    if not prog:
        return []
    base = os.path.basename(prog)
    if _interpreter(base):
        scripts = [a for a in argv[1:] if a.startswith("/") and exists(a)]
        if not scripts:
            return []
        prog = scripts[0]
    real = realpath(prog)
    name = os.path.basename(real)
    if name in NEVER or os.path.basename(prog) in NEVER or name.startswith("python") or \
            not real.startswith(ALLOWED_ROOTS) or not exists(real):
        return []
    return [real]


def app_classes(app_id: str, desktop_text: str) -> frozenset:
    """The window classes (lowercase) of an app's windows: its desktop id,
    the last part of it (org.gnome.Nautilus: nautilus), its program and
    StartupWMClass, as agent/state.py matches windows to apps. An
    interpreter or "flatpak" is not a class of the app."""
    f = _desktop_fields(desktop_text)
    try:
        argv = shlex.split(f.get("Exec", ""))
    except ValueError:
        argv = []
    while argv and (argv[0] == "env" or ("=" in argv[0] and not argv[0].startswith("/"))):
        argv = argv[1:]
    program = os.path.basename(argv[0]) if argv else ""
    if program in NEVER or _interpreter(program):
        program = ""
    names = {app_id, app_id.rsplit(".", 1)[-1], program, f.get("StartupWMClass", "")}
    return frozenset(n.lower() for n in names if n)


def is_app_window(window_class: str, classes) -> bool:
    c = (window_class or "").strip().lower()
    return bool(c) and (c in classes or c.rsplit(".", 1)[-1] in classes)


def app_seconds(apps: dict, classes) -> int:
    """Seconds of use of one app, from screentime's {class: seconds}."""
    return int(sum(s for c, s in (apps or {}).items() if is_app_window(c, classes)))


def hidden_entry(name: str) -> str:
    """The child's own copy of a blocked app's desktop entry: hidden."""
    clean = "".join(c for c in name if c.isprintable() and c not in "\n\r")[:100] or "App"
    return ("[Desktop Entry]\nType=Application\nName=%s\nExec=false\nNoDisplay=true\n"
            "X-Zeta-Family=blocked\n" % clean)


def is_our_entry(text: str) -> bool:
    return _desktop_fields(text).get("X-Zeta-Family") == "blocked"


# ================================================================ reading for people
def first_name(full: str, user: str) -> str:
    words = (full or "").replace(",", " ").split()
    return words[0] if words else user


def status(user: str, rules: dict, state: dict, now: _dt.datetime) -> dict:
    """What Settings and the voice say about one child."""
    kind, nxt = hours_state(rules, now)
    left = remaining(rules, state, now)
    end = deadline(rules, state, now)
    return {"user": user, "used": used_today(roll(state, now), now), "limit": int(rules.get("limit_minutes") or 0),
            "left": left, "hours": kind, "next_start": nxt.isoformat(timespec="minutes") if nxt else None,
            "until": end.isoformat(timespec="minutes") if end else None,
            "today_window": (rules.get("hours") or {}).get(DAYS[now.weekday()]),
            "logged_in": bool((state or {}).get("open"))}
