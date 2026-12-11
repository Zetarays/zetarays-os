# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone link (5.0): KDE Connect, installed by the user from the
software archive when asked, turned on and off in Settings › Phone.

What it gives:
  - Settings › Phone (ui/phone_page.py): install, the switch, paired phones,
    pairing requests, battery, the switch for the phone's notifications;
  - by voice (agent/cap_phone.py): send a file to the phone, ring it, its
    battery, its notifications (only when the user turned that on).

Off means off: kdeconnectd is not started (ZETA RAYS never runs
/etc/xdg/autostart, see zeta-autostart; the phone link adds its own entry to
~/.config/autostart only while it is on), ZETA does not call kdeconnect-cli
or the daemon's D-Bus name (either would start the daemon), and the
firewall ports 1714-1764 are closed. Turning it on opens them to the local
network only, through /usr/libexec/zeta-phone-firewall (administrator
password, polkit action org.zetarays.phone), which writes
/etc/nftables.d/zeta-phone.nft: the ports go into the phone_lan set of
/etc/nftables.conf, accepted only from the local_nets sets.

What KDE Connect may do with a paired phone is kept small: the first time
ZETA sees a newly paired phone it turns off every KDE Connect plugin except
battery, ring, share (files both ways) and ping, so the clipboard, remote
input, commands, contacts and SMS stay off (the user can turn them on in
KDE Connect's own settings: ZETA does it only once per phone). The phone's
notifications follow the switch on the page, every time.

Commands are argv lists, run with the C locale (their output is parsed).
The parsers are pure functions, tested by tools/tests/test_phone.py with
samples written from kdeconnect-cli's source (25.04).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from i18n import tr

PACKAGE = "kdeconnect"
CLI = "kdeconnect-cli"
DAEMON = "kdeconnectd"
BUS = "org.kde.kdeconnect"
DEVICE_IFACE = "org.kde.kdeconnect.device"
BATTERY_IFACE = "org.kde.kdeconnect.device.battery"
FIRST_PORT, LAST_PORT = 1714, 1764

FIREWALL_HELPER = "/usr/libexec/zeta-phone-firewall"
FIREWALL_FILE = "/etc/nftables.d/zeta-phone.nft"

# the plugins ZETA leaves on for a newly paired phone; the notifications
# plugin follows the switch of the page
KEPT_PLUGINS = ("kdeconnect_battery", "kdeconnect_findmyphone", "kdeconnect_share", "kdeconnect_ping")
NOTIFICATIONS_PLUGIN = "kdeconnect_notifications"
PHONE_TYPES = ("phone", "smartphone", "tablet")

# above this the page says it is a large download before installing
LARGE_DOWNLOAD = 100 * 1000 * 1000
COMMAND_SECONDS = 15
SEND_LIMIT = 4 * 1000 * 1000 * 1000            # 4 GB: a larger file is refused
RECENT_SECONDS = 24 * 3600                    # «this file»: the last one opened today

_ID = re.compile(r"[A-Za-z0-9_]{1,80}")
_ENV_DROP = ("LANGUAGE", "LC_MESSAGES")


# ================================================================ settings
def _config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def config_path() -> str:
    return os.path.join(_config_home(), "zeta", "phone.json")


def autostart_path() -> str:
    return os.path.join(_config_home(), "autostart", "zeta-phone.desktop")


DEFAULTS = {"enabled": False, "notifications": False, "configured": []}


def load_config(path: str | None = None) -> dict:
    """The user's choices; a missing or broken file gives the defaults
    (everything off), unknown keys are kept, missing ones get defaults."""
    cfg = dict(DEFAULTS, configured=[])
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update(data)
    except (OSError, ValueError):
        pass
    cfg["enabled"] = cfg.get("enabled") is True
    cfg["notifications"] = cfg.get("notifications") is True
    if not isinstance(cfg.get("configured"), list):
        cfg["configured"] = []
    return cfg


def save_config(cfg: dict, path: str | None = None) -> bool:
    path = path or config_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def autostart_text() -> str:
    """The login entry written while the phone link is on (zeta-autostart
    reads ~/.config/autostart only; TryExec skips it once KDE Connect is
    removed)."""
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=%s\n"
            "Comment=%s\n"
            "Exec=%s\n"
            "TryExec=%s\n"
            "Icon=zeta-phone\n"
            "NoDisplay=false\n"
            "X-ZETA-Phone=true\n") % (tr("Phone link"), tr("KDE Connect, turned on in Settings › Phone"),
                                       DAEMON, DAEMON)


def installed() -> bool:
    return bool(shutil.which(CLI))


def enabled() -> bool:
    """On, and KDE Connect is there: only then may ZETA talk to it."""
    return load_config()["enabled"] and installed()


def ports_open(path: str = FIREWALL_FILE) -> bool:
    """The saved firewall choice (the file is readable by everyone; only
    root can read the live rules)."""
    return os.path.isfile(path)


# ================================================================ commands
def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _ENV_DROP}
    env.update(LC_ALL="C.UTF-8", LANG="C.UTF-8")
    return env


def run(argv: list, timeout: float = COMMAND_SECONDS) -> tuple[int, str, str]:
    """(code, stdout, stderr), never an exception. Output in English."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=_env(),
                           stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr
    except FileNotFoundError:
        return 127, "", ""
    except subprocess.TimeoutExpired:
        return 124, "", ""
    except OSError as e:
        return 1, "", str(e)


def valid_id(device_id: str) -> bool:
    """A device id as KDE Connect makes them: also a D-Bus path element."""
    return bool(_ID.fullmatch(device_id or ""))


def device_path(device_id: str) -> str:
    if not valid_id(device_id):
        raise ValueError("bad device id")
    return "/modules/kdeconnect/devices/" + device_id


def cli_list() -> list:
    return [CLI, "--list-devices"]


def cli_refresh() -> list:
    return [CLI, "--refresh"]


def cli_ring(device_id: str) -> list:
    return [CLI, "--device", _checked(device_id), "--ring"]


def cli_share(device_id: str, path: str) -> list:
    # an absolute path, so a name starting with "-" is never an option
    return [CLI, "--device", _checked(device_id), "--share", os.path.abspath(path)]


def cli_notifications(device_id: str) -> list:
    return [CLI, "--device", _checked(device_id), "--list-notifications"]


def cli_pair(device_id: str) -> list:
    return [CLI, "--device", _checked(device_id), "--pair"]


def cli_unpair(device_id: str) -> list:
    return [CLI, "--device", _checked(device_id), "--unpair"]


def _checked(device_id: str) -> str:
    if not valid_id(device_id):
        raise ValueError("bad device id")
    return device_id


def busctl_properties(device_id: str) -> list:
    return ["busctl", "--user", "--json=short", "call", BUS, device_path(device_id),
            "org.freedesktop.DBus.Properties", "GetAll", "s", DEVICE_IFACE]


def busctl_battery(device_id: str) -> list:
    return ["busctl", "--user", "--json=short", "call", BUS, device_path(device_id) + "/battery",
            "org.freedesktop.DBus.Properties", "GetAll", "s", BATTERY_IFACE]


def busctl_device_call(device_id: str, method: str, *args) -> list:
    """acceptPairing, cancelPairing, setPluginEnabled sb NAME BOOL."""
    if method not in ("acceptPairing", "cancelPairing", "setPluginEnabled"):
        raise ValueError("method not allowed")
    argv = ["busctl", "--user", "call", BUS, device_path(device_id), DEVICE_IFACE, method]
    if method == "setPluginEnabled":
        name, on = args
        if not re.fullmatch(r"kdeconnect_[a-z_]{1,40}", name):
            raise ValueError("bad plugin name")
        argv += ["sb", name, "true" if on else "false"]
    return argv


# ================================================================ parsers
@dataclass
class Device:
    id: str
    name: str
    paired: bool = False
    reachable: bool = False
    requested: bool = False          # the phone asked to pair with this computer
    kind: str = ""                   # phone, tablet, desktop, laptop, tv
    key: str = ""                    # verification key shown while pairing
    plugins: tuple = ()
    battery: int | None = None
    charging: bool | None = None


_LINE = re.compile(r"^- (?P<name>.*): (?P<id>[A-Za-z0-9_]+) ?(?:\((?P<status>[^()]*)\))?\s*$")


def parse_devices(text: str) -> list[Device]:
    """`kdeconnect-cli --list-devices` in English:
    "- NAME: ID (paired and reachable)" | "(reachable)" | "(paired)" | ""."""
    out, seen = [], set()
    for line in (text or "").splitlines():
        m = _LINE.match(line.rstrip())
        if not m or m.group("id") in seen:
            continue
        status = (m.group("status") or "").strip().lower()
        seen.add(m.group("id"))
        out.append(Device(id=m.group("id"), name=m.group("name").strip() or m.group("id"),
                          paired="paired" in status, reachable="reachable" in status))
    return out


def parse_notifications(text: str) -> list[tuple[str, str]]:
    """`kdeconnect-cli --list-notifications`: "- APP: TITLE" per line."""
    out = []
    for line in (text or "").splitlines():
        if not line.startswith("- "):
            continue
        app, sep, title = line[2:].partition(": ")
        if not sep:
            app, title = line[2:], ""
        app, title = app.strip(), title.strip()
        if app or title:
            out.append((app, title))
    return out


def _unwrap(v):
    """busctl JSON: {"type": "s", "data": X} -> X, recursively for variants."""
    while isinstance(v, dict) and set(v) == {"type", "data"}:
        v = v["data"]
    return v


def parse_properties(text: str) -> dict:
    """`busctl --json=short call ... GetAll` -> {name: value}."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return {}
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    if isinstance(data, list):
        data = next((d for d in data if isinstance(d, dict)), {})
    if not isinstance(data, dict):
        return {}
    return {k: _unwrap(v) for k, v in data.items()}


_URI = re.compile(r"^'(?P<url>[^']+)' (?P<file>\S+) (?P<size>\d+) ")
_AFTER = re.compile(r"After this operation, ([\d.,]+ ?[kMG]?B) of additional disk space will be used")


def parse_print_uris(text: str) -> dict:
    """`apt-get install --print-uris -q ...` in English: the packages to
    download and their size, and the space they take once installed."""
    count = total = 0
    for line in (text or "").splitlines():
        m = _URI.match(line.strip())
        if m:
            count += 1
            total += int(m.group("size"))
    m = _AFTER.search(text or "")
    return {"packages": count, "download": total, "installed": m.group(1) if m else ""}


def install_size_argv() -> list:
    return ["apt-get", "install", "--print-uris", "-q", "-y", "--no-install-recommends",
            "-o", "Debug::NoLocking=1", "--", PACKAGE]


def size_text(n: int) -> str:
    if n >= 1000 * 1000 * 1000:
        return "%.1f GB" % (n / 1e9)
    if n >= 1000 * 1000:
        return "%d MB" % round(n / 1e6)
    return "%d kB" % max(1, round(n / 1e3))


# ================================================================ choosing
def pick_device(devices: list[Device]) -> tuple[Device | None, str]:
    """The phone a voice command is for: the one paired and connected now.
    (device, "") or (None, why not, as a sentence)."""
    paired = [d for d in devices if d.paired]
    if not paired:
        return None, tr("No phone is paired with this computer yet: open Settings › Phone to pair it.")
    near = [d for d in paired if d.reachable]
    if not near:
        names = ", ".join(d.name for d in paired[:3])
        return None, tr("{name} is not connected now: check that it is on the same Wi-Fi as this "
                        "computer and that KDE Connect is open on it.").format(name=names)
    phones = [d for d in near if not d.kind or d.kind in PHONE_TYPES]
    if len(phones) == 1:
        return phones[0], ""
    if not phones and len(near) == 1:
        return near[0], ""
    names = ", ".join(d.name for d in (phones or near)[:4])
    return None, tr("More than one device is connected ({names}): for now I can talk to one at a "
                    "time. Unpair the others in Settings › Phone.").format(names=names)


# ================================================================ the daemon
def devices(details: bool = True) -> list[Device]:
    """The devices KDE Connect knows, when the phone link is on ([] when
    off: asking would start the daemon)."""
    if not enabled():
        return []
    rc, out, _err = run(cli_list())
    if rc != 0:
        return []
    found = parse_devices(out)
    if details:
        for d in found:
            if not (d.paired or d.reachable):
                continue
            rc, out, _err = run(busctl_properties(d.id), timeout=5)
            p = parse_properties(out) if rc == 0 else {}
            d.requested = p.get("isPairRequestedByPeer") is True
            d.kind = str(p.get("type") or "")
            d.key = str(p.get("verificationKey") or "") if d.requested else ""
            d.plugins = tuple(p.get("supportedPlugins") or ())
            if d.paired and d.reachable:
                d.battery, d.charging = battery(d.id)
        tidy_plugins(found)
    return found


def battery(device_id: str) -> tuple[int | None, bool | None]:
    rc, out, _err = run(busctl_battery(device_id), timeout=5)
    if rc != 0:
        return None, None
    p = parse_properties(out)
    charge = p.get("charge")
    if not isinstance(charge, int) or isinstance(charge, bool) or not 0 <= charge <= 100:
        return None, None
    charging = p.get("isCharging")
    return charge, (charging if isinstance(charging, bool) else None)


def plugin_changes(device: Device, first_time: bool, notifications: bool) -> list[tuple[str, bool]]:
    """[(plugin, on)] to apply to a paired device: the first time every
    plugin outside KEPT_PLUGINS goes off; the notifications plugin always
    follows the user's switch."""
    changes = []
    if first_time:
        for name in device.plugins:
            if name not in KEPT_PLUGINS and name != NOTIFICATIONS_PLUGIN:
                changes.append((name, False))
    changes.append((NOTIFICATIONS_PLUGIN, bool(notifications)))
    return changes


def tidy_plugins(found: list[Device]) -> None:
    """Apply plugin_changes to the paired devices (see the module text)."""
    cfg = load_config()
    done = list(cfg["configured"])
    changed = False
    for d in found:
        if not (d.paired and d.reachable):
            continue                  # not connected now: its plugins are not known
        first = d.id not in done
        if first and not d.plugins:
            continue
        ok = True
        for name, on in plugin_changes(d, first, cfg["notifications"]):
            ok = run(busctl_device_call(d.id, "setPluginEnabled", name, on), timeout=5)[0] == 0 and ok
        if first and ok:
            done.append(d.id)
            changed = True
    if changed:
        cfg["configured"] = done[-50:]
        save_config(cfg)


def forget_device(device_id: str) -> None:
    """After an unpair: a new pairing of the same phone gets the small set
    of plugins again."""
    cfg = load_config()
    if device_id in cfg["configured"]:
        cfg["configured"] = [d for d in cfg["configured"] if d != device_id]
        save_config(cfg)


def daemon_pids(proc: str = "/proc") -> list[int]:
    """This user's kdeconnectd processes (by /proc, never by pattern)."""
    uid, pids = os.getuid(), []
    try:
        names = os.listdir(proc)
    except OSError:
        return []
    for n in names:
        if not n.isdigit():
            continue
        try:
            with open(os.path.join(proc, n, "comm"), encoding="utf-8") as f:
                comm = f.read().strip()
            if comm == DAEMON and os.stat(os.path.join(proc, n)).st_uid == uid:
                pids.append(int(n))
        except (OSError, ValueError):
            continue
    return pids


def stop_daemon() -> bool:
    for pid in daemon_pids():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    import time
    for _ in range(20):
        if not daemon_pids():
            return True
        time.sleep(0.1)
    return not daemon_pids()


# ================================================================ on and off
def firewall(action: str) -> tuple[bool, str]:
    """Open or close the ports through the helper (administrator password).
    (ok, error sentence); the user closing the password window is an error."""
    from ui.page_tools import pkexec_helper   # noqa: PLC0415 - GTK only when the page uses it
    ok, outcome = pkexec_helper(FIREWALL_HELPER, action, timeout=120)
    if outcome is None:
        return False, tr("The password was not given: nothing changed.")
    # the helper's own words are English and technical: the page says it plainly
    return ok, "" if ok else tr("The firewall could not be changed.")


def write_autostart(on: bool, path: str | None = None) -> None:
    path = path or autostart_path()
    try:
        if on:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(autostart_text())
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def turn_on(firewall_fn=None) -> tuple[bool, str]:
    """Ports open to the local network, the daemon started, at every login
    too. Nothing is saved as on if the ports could not be opened."""
    if not installed():
        return False, tr("KDE Connect is not installed.")
    ok, err = (firewall_fn or firewall)("open")
    if not ok:
        return False, err
    cfg = load_config()
    cfg["enabled"] = True
    save_config(cfg)
    write_autostart(True)
    run(cli_refresh(), timeout=10)        # starts the daemon (D-Bus) and looks for phones
    return True, tr("Phone link on.")


def turn_off(firewall_fn=None) -> tuple[bool, str]:
    """The daemon stopped, no login entry, the ports closed."""
    cfg = load_config()
    cfg["enabled"] = False
    save_config(cfg)
    write_autostart(False)
    stopped = stop_daemon()
    ok, err = (firewall_fn or firewall)("close") if ports_open() else (True, "")
    if not ok:
        return False, tr("Phone link off, but the firewall ports are still open: {error}").format(error=err)
    if not stopped:
        return False, tr("Phone link off, but KDE Connect did not stop: it will not start at the next login.")
    return True, tr("Phone link off: KDE Connect stopped and its ports closed.")


def set_notifications(on: bool) -> bool:
    cfg = load_config()
    cfg["notifications"] = bool(on)
    if not save_config(cfg):
        return False
    if enabled():
        for d in devices(details=False):
            if d.paired:
                run(busctl_device_call(d.id, "setPluginEnabled", NOTIFICATIONS_PLUGIN, bool(on)), timeout=5)
    return True


# ================================================================ installing
def install_size() -> dict:
    """What installing KDE Connect downloads, asked to apt without network
    and without privileges: {"packages", "download", "installed", "error"}."""
    rc, out, err = run(install_size_argv(), timeout=120)
    info = parse_print_uris(out)
    if rc != 0 and not info["packages"]:
        info["error"] = (err or out).strip().splitlines()[-1:] or [""]
        info["error"] = info["error"][0][:200]
    return info


def install_in_terminal(launch=None) -> None:
    """apt in a terminal, as for every other installation (pkexec asks the
    password, the user sees what happens), without the recommended packages
    (KDE's System Settings); a notification tells how it went."""
    script = r'''
foot -e sh -c 'printf "\033[1;34m%s\033[0m\n\n" "$1"; pkexec apt-get install -y --no-install-recommends -- kdeconnect; printf "\n%s" "$2"; read _' _ "$1" "$2"
if dpkg-query -W -f='${Status}' kdeconnect 2>/dev/null | grep -q "install ok installed"; then
  notify-send -a ZETA -i zeta-phone "$3" "$4"
else
  notify-send -a ZETA -i dialog-warning "$5" "$6"
fi
'''
    argv = ["sh", "-c", script, "_", tr("ZETA: installing KDE Connect"), tr("Press Enter to close."),
            tr("KDE Connect is installed"), tr("Turn on the phone link in Settings › Phone."),
            tr("KDE Connect was not installed"), tr("The installation failed or was canceled.")]
    if launch is not None:
        launch(argv)
        return
    subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ================================================================ the file to send
def _protected(path: str, listing: str = "/etc/zeta/protected-paths") -> bool:
    real = os.path.realpath(path)
    try:
        with open(listing, encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.split("#", 1)[0].strip()
                if ln.startswith("/"):
                    p = os.path.realpath(ln).rstrip("/") or "/"
                    if real == p or real.startswith(p + "/"):
                        return True
    except OSError:
        pass
    return False


def sendable(path: str, home: str | None = None) -> str:
    """"" when the file may go to the phone, else why not (a sentence).
    Only regular files of the home folder or of an external drive; never a
    hidden folder (keys, settings), a key or password file, a protected path."""
    if not path or not os.path.isfile(path):
        return tr("I can't find that file.")
    real = os.path.realpath(path)
    home = os.path.realpath(home or os.path.expanduser("~"))
    roots = [home, "/media", "/mnt", "/run/media"]
    if not any(real.startswith(r.rstrip("/") + "/") for r in roots):
        return tr("I only send files of your home folder or of an external drive.")
    rel = real[len(home):] if real.startswith(home + "/") else real
    secret = (".kdbx", ".kdb", ".gpg", ".asc", ".pem", ".key", ".p12", ".pfx", ".ovpn", ".psafe3")
    if any(part.startswith(".") for part in rel.split("/") if part) or real.lower().endswith(secret) \
            or os.path.basename(real).startswith("id_"):
        return tr("That looks like a private file (keys, passwords or settings): I won't send it.")
    if _protected(real):
        return tr("That file is in a protected folder: I won't send it.")
    try:
        if os.path.getsize(real) > SEND_LIMIT:
            return tr("That file is larger than 4 GB: send it with a cable or a USB stick.")
    except OSError:
        return tr("I can't read that file.")
    return ""


def path_of(text: str, home: str | None = None) -> str:
    """A file path or file:// address in a piece of text (one line), else ""."""
    t = (text or "").strip().strip("'\"")
    if not t or "\n" in t:
        return ""
    if t.startswith("file://"):
        u = urlparse(t)
        t = unquote(u.path) if u.netloc in ("", "localhost") else ""
    elif t.startswith("~/"):
        t = os.path.join(home or os.path.expanduser("~"), t[2:])
    return t if t.startswith("/") and os.path.isfile(t) else ""


def uri_list(text: str) -> list[str]:
    """Local files of a text/uri-list (what Files puts on the clipboard)."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            p = path_of(line)
            if p:
                out.append(p)
    return out


def _wl_paste(args: list) -> str:
    rc, out, _err = run(["wl-paste", "--no-newline"] + args, timeout=3)
    return out if rc == 0 else ""


def file_to_send(explicit: str = "", primary=None, clipboard_files=None, recent=None) -> tuple[str, str]:
    """(path, where it came from) for «send this file»: the path said, else
    a file path selected on screen, else files copied in Files (only when
    exactly one), else the last file opened in the last day. ("", "") when
    there is none. The callables replace wl-paste and the recent list in
    tests."""
    if explicit:
        p = path_of(explicit) or (os.path.expanduser(explicit) if explicit.startswith("~") else explicit)
        return p, "said"
    primary = primary or (lambda: _wl_paste(["--primary", "--type", "text"]))
    p = path_of(primary())
    if p:
        return p, "selection"
    clipboard_files = clipboard_files or (lambda: uri_list(_wl_paste(["--type", "text/uri-list"])))
    files = clipboard_files()
    if len(files) == 1:
        return files[0], "copied"
    if recent is None:
        import time
        from intelligence import resume
        found = resume.recent_files(time.time() - RECENT_SECONDS)
        recent = [d["path"] for d in found]
    if recent:
        return recent[0], "recent"
    return "", ""
