# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — customizable dock.

The dock is not fixed: the user chooses which applications to show (from
Settings › Dock). The choice is saved in ~/.config/zeta/dock.json and from it
the Waybar configuration (~/.config/waybar/config.jsonc) is regenerated and
hot-reloaded. If something goes wrong, the existing bar stays intact: a
broken file is never generated.
"""
from __future__ import annotations

import json
import locale
import re
import shlex
import os
import signal
import subprocess
from pathlib import Path

from i18n import tr
from system import load_json, run, save_json, spawn_reaped

HOME = Path(os.path.expanduser("~"))
CFG = HOME / ".config" / "zeta"
DOCK_FILE = CFG / "dock.json"
WAYBAR = HOME / ".config" / "waybar" / "config.jsonc"
# Dock spacing (Settings > Dock), imported by the bar's style.css
STYLE = HOME / ".config" / "waybar" / "dock.css"
# Colors of the clock calendar that follow the accent: a Waybar "include"
# written by zeta-dock-state, so the generated config never holds a color
CLOCK_COLORS = "~/.config/waybar/clock-colors.json"
# "With a dot" icon templates (the dot color is filled in by zeta-dock-state)
DOT_DIR = HOME / ".cache" / "zeta" / "dock"
SPACING_FILE = CFG / "dock-spacing"
DEFAULT_SPACING = 8     # pixels between two dock icons (the 3.5 look: 4 + 4)

DOCK_SIGNAL = 12        # SIGRTMIN+12: windows opened/closed (sent by zeta-workspaces)
# The dock images are refreshed by the signal above; Waybar still wants an
# interval for an "exec" image (without one some versions rerun it
# continuously): once a day is a safety net, not polling.
SAFETY_INTERVAL = 86400
BATTERY_SIGNAL = 17     # SIGRTMIN+17: the battery changed (sent by udev, zeta-device-event)


def running_file() -> str:
    """Names (window classes and programs) of the open windows, one per line,
    written by "zeta-workspaces listen" on every window opened or closed."""
    base = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return os.path.join(base, "zeta-running")

# Default dock: quick access to the system's main functions.
DEFAULT = [
    {"cmd": "thunar",             "name": tr("Files"),     "icon": "org.xfce.thunar"},
    {"cmd": "foot",               "name": tr("Terminal"),  "icon": "foot"},
    {"cmd": "firefox-esr",        "name": "Firefox",       "icon": "firefox-esr"},
    # Mail (Thunderbird): tooltip, a dot while it is open, "New Message" in
    # the menu. The dock asks for the state only when a window opens or closes
    # (signal from zeta-workspaces): no periodic polling.
    {"cmd": "zeta-mail",         "name": tr("Mail"),      "icon": "zeta-mail",
     "status": "zeta-mail status", "actions": [[tr("New Message"), "zeta-mail new"]]},
    {"cmd": "gnome-text-editor",  "name": tr("Editor"),    "icon": "org.gnome.TextEditor"},
    {"cmd": "zeta-monitor",       "name": tr("Monitor"),   "icon": "zeta-monitor"},
    {"cmd": "zeta-security",     "name": tr("Security"),  "icon": "zeta-security"},
    # the same entry as Settings (Synaptic stays inside it, "Advanced")
    {"cmd": "zeta-settings software-update", "name": tr("Software Update"), "icon": "zeta-software-update"},
    {"cmd": "zeta-settings",  "name": tr("Settings"),  "icon": "zeta-settings"},
]


def _app_registry():
    from system import applications
    return applications


def resolve_icon(name: str) -> str:
    """Icon name -> file path: the same result as the app menu (ZETA RAYS
    theme, Adwaita, hicolor in every size, Flatpak and home-directory apps,
    pixmaps). Previously only three folders were checked here, and apps whose
    icon existed only as PNG (48x48, 256x256...) got the generic one in the
    Dock."""
    return _app_registry().icon_file(name)


def installed_apps() -> list[dict]:
    """Applications offered for the Dock: the same as in the menu."""
    return [{"id": a.id, "name": a.name, "icon": a.icon, "exec": a.command}
            for a in _app_registry().menu()]


def entry_from_app(app) -> dict:
    """Dock entry for an app from the registry: it launches as from the menu
    (zeta-app launch), and the id avoids duplicates and is used to remove it."""
    return {"app": app.id, "cmd": "zeta-app launch %s" % shlex.quote(app.id),
            "name": app.name, "icon": app.icon}


def load_dock() -> list[dict]:
    data = load_json(DOCK_FILE)
    if isinstance(data, list) and data:
        entries = [e for e in data if isinstance(e, dict) and e.get("cmd")]
        for e in entries:
            # docks saved by the earlier 1.7: Mail's own menu became an
            # entry of the shared menu
            if e.pop("menu", None) == "zeta-mail menu":
                e.setdefault("actions", [[tr("New Message"), "zeta-mail new"]])
            # docks saved before the Software Update icon got its tile:
            # the bare glyph looked larger than the other icons
            if e.get("icon") == "zeta-update":
                e["icon"] = "zeta-software-update"
        return entries
    return list(DEFAULT)


def save_dock(entries: list[dict]) -> None:
    save_json(DOCK_FILE, entries, indent=2, ensure_ascii=False)


def entry_from_desktop(app: dict) -> dict:
    """Turn an app from installed_apps() into a dock entry."""
    a = _app_registry().find(app.get("id", ""))
    if a is not None:
        return entry_from_app(a)
    return {"cmd": app["exec"], "name": app["name"], "icon": app.get("icon", "")}


def present() -> set:
    """Ids of the apps already in the Dock (including old entries without an id)."""
    reg = _app_registry()
    ids = set()
    for e in load_dock():
        if e.get("app"):
            ids.add(e["app"])
        else:
            a = reg.from_command(e.get("cmd", ""))
            if a is not None:
                ids.add(a.id)
    return ids


def position() -> str:
    """Bar at the bottom or at the top (Settings › Dock).

    Left and right are refused on purpose. The bar is one Waybar row with the
    launcher, workspaces, Dock, minimized thumbnails (16:10), status icons and
    a two-line clock, and several programs place things against a horizontal
    bar: the minimize animation and the right-click menus (zeta-minimize,
    zeta-dock), the clipboard and mail popups. A side bar would need all of
    them redone and checked on screen, or it would be a half feature."""
    try:
        v = (CFG / "dock-position").read_text().strip()
    except OSError:
        return "bottom"
    return v if v in ("bottom", "top") else "bottom"


def bar_icon(name: str, fallback: str) -> str:
    """Bar icon recolored for the theme (generated by zeta-accent)."""
    p = CFG / "bar" / name
    return str(p) if p.exists() else fallback


def icon_size() -> int:
    """Dock icon size chosen in Settings > Appearance."""
    try:
        v = int((CFG / "icon-size").read_text().strip())
    except (OSError, ValueError):
        return 42
    return v if 28 <= v <= 64 else 42


def spacing() -> int:
    """Pixels between two dock icons (Settings > Dock), 0-16."""
    try:
        v = int(SPACING_FILE.read_text().strip())
    except (OSError, ValueError):
        return DEFAULT_SPACING
    return v if 0 <= v <= 16 else DEFAULT_SPACING


def set_spacing(value: int) -> None:
    value = max(0, min(16, int(value)))
    CFG.mkdir(parents=True, exist_ok=True)
    from system import atomic_write
    atomic_write(SPACING_FILE, "%d\n" % value)


def render_style(space: int) -> str:
    """dock.css: the space between the icons, half on each side. The selector
    is more specific than the one in style.css, which keeps the default."""
    left = space // 2
    return ("/* ZETA RAYS: dock spacing (generated by zeta-dock from Settings > Dock;\n"
            "   do not edit by hand) */\n"
            "window#waybar #dock image {\n"
            "  margin-left: %dpx;\n"
            "  margin-right: %dpx;\n"
            "}\n" % (left, space - left))


def move(entries: list, i: int, step: int) -> list | None:
    """The dock with icon i moved one place left (step -1) or right (+1);
    None if it cannot move."""
    j = i + step
    if not (0 <= i < len(entries)) or not (0 <= j < len(entries)) or step not in (-1, 1):
        return None
    out = list(entries)
    out[i], out[j] = out[j], out[i]
    return out


# ------------------------------------------------------------- open windows
# Names that say nothing about the app: never used to match a window.
_GENERIC = {"", "sh", "bash", "dash", "env", "python3", "python", "perl", "flatpak", "bwrap",
            "pkexec", "sudo", "zeta-app", "xdg-open", "gio", "electron", "java", "wine"}


def program_name(cmdline: list) -> str:
    """firefox-esr, foot, zeta-settings (also for Python and shell scripts)."""
    if not cmdline:
        return ""
    b = os.path.basename(cmdline[0])
    if re.match(r"(python3?(\.\d+)?|sh|bash|dash)$", b) and len(cmdline) > 1:
        for x in cmdline[1:]:
            if not x.startswith("-"):
                return os.path.basename(x)
    return b


def _cmdline(pid) -> list:
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as f:
            return [x.decode(errors="replace") for x in f.read().split(b"\0") if x]
    except (OSError, ValueError, TypeError):
        return []


def window_names(client: dict, cmdline=None) -> set:
    """The names a Hyprland window answers to: class and initial class (whole
    and their last dotted part, "org.gnome.TextEditor" -> "texteditor") and
    the program that owns it. Lowercase."""
    names = set()
    for key in ("class", "initialClass"):
        c = str(client.get(key) or "").strip().lower()
        if c:
            names.add(c)
            names.add(c.rsplit(".", 1)[-1])
    if cmdline is None and client.get("pid"):
        cmdline = _cmdline(client["pid"])
    prog = program_name(cmdline or []).lower()
    if prog:
        names.add(prog)
    return names - _GENERIC


def app_names(app) -> set:
    """The names (see window_names) a window of a registry app can carry:
    .desktop id, its last dotted part, StartupWMClass, Flatpak id, program."""
    stem = app.id[:-8] if app.id.endswith(".desktop") else app.id
    names = {stem, stem.rsplit(".", 1)[-1], getattr(app, "wm_class", "") or "",
             getattr(app, "flatpak_id", "") or ""}
    for n in list(names):
        names.add(n.rsplit(".", 1)[-1])
    if app.executable and app.source != "flatpak":
        names.add(os.path.basename(app.executable))
    return {n.lower() for n in names} - _GENERIC


def entry_names(entry: dict, app=None) -> set:
    """Names for a dock icon: those of its app, or of its command."""
    if app is not None:
        return app_names(app)
    try:
        argv = shlex.split(entry.get("cmd", ""))
    except ValueError:
        argv = entry.get("cmd", "").split()
    while argv and (argv[0] == "env" or "=" in argv[0]):
        argv.pop(0)
    return ({os.path.basename(argv[0]).lower()} - _GENERIC) if argv else set()


def running_names(clients: list, skip=()) -> set:
    """Names of every window (minimized ones too), for the running file."""
    out = set()
    for c in clients:
        if not c.get("mapped", True) or c.get("address") in skip:
            continue
        out |= window_names(c)
    return out


def write_running(names: set, path: str | None = None) -> None:
    path = path or running_file()
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w") as f:
        f.write("".join(n + "\n" for n in sorted(names)))
    os.replace(tmp, path)


# ------------------------------------------------------------- dot icons
DOT = ('<circle cx="32" cy="57" r="3.2" '
       'style="fill:@DOT@;stroke:#000000;stroke-opacity:0.35;stroke-width:1"/>')
_ATTR = re.compile(r"""\s(?:width|height|x|y)\s*=\s*(?:"[^"]*"|'[^']*')""")


def _length(attrs: str, name: str):
    m = re.search(r"""\s%s\s*=\s*["']\s*([0-9.]+)\s*(px)?\s*["']""" % name, attrs)
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def _nested_svg(text: str) -> str | None:
    """An SVG icon as a nested <svg> filling a 64x64 canvas, or None."""
    if "<!ENTITY" in text:
        return None
    text = re.sub(r"<\?xml[^>]*\?>", "", text)
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text)
    m = re.search(r"<svg\b([^>]*)>", text)
    if not m or m.group(1).rstrip().endswith("/"):
        return None
    attrs = m.group(1)
    if "viewBox" not in attrs:
        w, h = _length(attrs, "width"), _length(attrs, "height")
        if not w or not h:
            return None
        attrs += ' viewBox="0 0 %g %g"' % (w, h)
    attrs = _ATTR.sub("", attrs)
    return '<svg%s x="0" y="0" width="64" height="64">%s' % (attrs, text[m.end():])


def dot_template(icon: str) -> str | None:
    """The icon with the "open" dot of the Mail icon (bottom center), the
    dot color left as @DOT@ for zeta-dock-state. None if not possible."""
    ext = os.path.splitext(icon)[1].lower()
    try:
        if ext == ".svg":
            inner = _nested_svg(Path(icon).read_text(encoding="utf-8", errors="replace"))
        elif ext in (".png", ".jpg", ".jpeg"):
            import base64          # imported here: zeta-minimize keeps this module resident
            data = base64.b64encode(Path(icon).read_bytes()).decode("ascii")
            inner = ('<image x="0" y="0" width="64" height="64" '
                     'preserveAspectRatio="xMidYMid meet" xlink:href="data:%s;base64,%s"/>'
                     % ("image/png" if ext == ".png" else "image/jpeg", data))
        else:
            return None
    except OSError:
        return None
    if inner is None:
        return None
    return ('<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            'width="64" height="64" viewBox="0 0 64 64">%s%s</svg>\n' % (inner, DOT))


def dot_template_path(icon: str) -> Path:
    """Template file of an icon: named after the icon and its version, so a
    changed icon gets a new one (and a new bar configuration)."""
    try:
        st = os.stat(icon)
        version = "%d-%d" % (st.st_mtime_ns, st.st_size)
    except OSError:
        version = ""
    import hashlib             # OpenSSL: loaded only when the bar is generated
    key = hashlib.sha1(("%s\0%s" % (icon, version)).encode()).hexdigest()[:16]
    return DOT_DIR / ("%s.in" % key)


def write_dot_templates(icons: list) -> None:
    """Write the missing templates and remove those of icons no longer in
    the dock, with the colored copies made from them."""
    try:
        DOT_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    keep = set()
    for icon in icons:
        tpl = dot_template_path(icon)
        keep.add(tpl.name[:-3])
        if tpl.exists():
            continue
        text = dot_template(icon)
        if text is None:
            continue
        try:
            from system import atomic_write
            atomic_write(tpl, text)
        except OSError:
            pass
    try:
        accent = (CFG / "accent-rendered").read_text().strip().lstrip("#").upper()
    except OSError:
        accent = ""
    try:
        for f in DOT_DIR.iterdir():
            key, _dash, color = f.name.split(".", 1)[0].partition("-")
            # colored copies of an earlier accent go too
            if key not in keep or (color and accent and color.upper() != accent):
                f.unlink()
    except OSError:
        pass


def _clock_pref(name: str) -> bool:
    """A bar clock choice from Settings › Date & Time (on unless "0")."""
    try:
        return (CFG / name).read_text().strip() != "0"
    except OSError:
        return True


def _clock_locale() -> str:
    """Language of the bar clock: the user's (LC_ALL, LC_TIME, LANG), if it
    is actually installed. Waybar cannot use a missing locale (the clock
    would disappear): in that case C.UTF-8."""
    loc = ""
    for var in ("LC_ALL", "LC_TIME", "LANG"):
        loc = os.environ.get(var, "")
        if loc:
            break
    if not loc or loc in ("C", "POSIX"):
        return "C.UTF-8"
    try:
        previous = locale.setlocale(locale.LC_TIME)
    except locale.Error:
        return "C.UTF-8"
    try:
        locale.setlocale(locale.LC_TIME, loc)
        return loc
    except locale.Error:
        return "C.UTF-8"
    finally:
        try:
            locale.setlocale(locale.LC_TIME, previous)
        except locale.Error:
            pass


def opens_page(entry: dict) -> bool:
    """An entry whose command opens one page or mode of an app ("zeta-settings
    software-update"): a click runs it as it is, even when the app already has
    a window (focusing that window would not show the page), and the icon
    gets no dot (the app's window is not this page)."""
    cmd = entry.get("cmd", "")
    try:
        words = shlex.split(cmd)
    except ValueError:
        return False
    return len(words) > 1 and words[:2] != ["zeta-app", "launch"]


def click_command(entry: dict, app=None) -> str:
    """Left click on a dock icon: the app's window comes to the front
    (restored if minimized); only without one is the app started. Entries
    with their own status (Mail) and commands that match no app run as they
    are. An old entry with a plain command keeps that command for starting."""
    cmd = entry.get("cmd", "")
    if entry.get("status") or app is None or opens_page(entry):
        return cmd
    argv = ["zeta-app", "launch", "--focus", app.id]
    standard = {"zeta-app launch %s" % shlex.quote(x) for x in (app.id, entry.get("app") or app.id)}
    if cmd and cmd not in standard:
        argv += ["--command", cmd]
    return " ".join(shlex.quote(x) for x in argv)


def render_config(dock: list[dict]) -> dict:
    """Full Waybar configuration with the requested dock."""
    dock_modules = []
    images = {}
    size = icon_size()
    reg = _app_registry()
    # Date formats (strftime) for the clock: the order of day and month
    # changes from language to language, so they go through translations.
    # xgettext:no-python-format
    short_date = tr("%a %b %d")              # below the time, in the bar
    # xgettext:no-python-format
    long_date = tr("%A, %B %d, %Y")         # tooltip above the calendar
    for i, e in enumerate(dock):
        key = "image#dock%d" % i
        dock_modules.append(key)
        # the icon comes from the app registry: if the app changes it (an
        # update, or "Change icon…") the Dock follows
        icon = e.get("icon", "")
        app = reg.find(e["app"]) if e.get("app") else reg.from_command(e.get("cmd", ""))
        if app is not None and (e.get("app") or app.custom_icon) and app.icon:
            icon = app.icon
        path = resolve_icon(icon)
        images[key] = {
            "path": path,
            "size": size, "tooltip": False,
            "on-click": click_command(e, app),
        }
        names = set() if opens_page(e) else entry_names(e, app)
        if names and not e.get("status"):
            # a dot while the app has a window: zeta-dock-state prints the
            # icon or its "with dot" copy, rerun only when a window opens or
            # closes (signal from zeta-workspaces), never on a timer
            del images[key]["path"]
            images[key].update({
                "exec": " ".join(shlex.quote(x) for x in
                                 ["zeta-dock-state", path, str(dot_template_path(path))]
                                 + sorted(names)),
                "signal": DOCK_SIGNAL, "interval": SAFETY_INTERVAL})
        if e.get("status"):
            # icon and tooltip come from a short command, rerun on the
            # SIGRTMIN+12 signal (windows opened or closed); the long
            # interval is only a safety net
            del images[key]["path"]
            images[key].update({"exec": e["status"], "signal": DOCK_SIGNAL,
                                "interval": 300, "tooltip": True})
        # right click: the same menu for every icon (Open, Close if open,
        # Remove from Dock, Options, App settings)
        images[key]["on-click-right"] = "zeta-dock menu %d" % i

    cfg = {
        # the calendar colors that follow the accent (written by
        # zeta-dock-state clock): a missing file is skipped by Waybar
        "include": [CLOCK_COLORS],
        "layer": "top", "position": position(), "height": max(60, size + 18),
        "margin-left": 12, "margin-right": 12, "spacing": 0,
        ("margin-bottom" if position() == "bottom" else "margin-top"): 12,
        "modules-left": ["image#launcher", "group/workspaces"],
        "modules-center": ["group/dock", "group/minimized"],
        "modules-right": ["custom/windowlist", "custom/keyboard", "image#osk", "image#dnd", "privacy", "image#search",
                          "image#net", "image#vol", "image#bat", "clock", "image#power"],
        # Windows list button, only when the windows have no title bars
        # (hyprbars not loaded): then it is the mouse way to reach, close and
        # minimize every window. Otherwise zeta-windows prints nothing and
        # Waybar hides the module.
        "custom/windowlist": {
            # the title bars only come or go when Hyprland starts: the
            # interval is a safety net, signal 9 refreshes it at once
            "exec": "zeta-windows button", "interval": 600, "signal": 9,
            "on-click": "zeta-windows", "tooltip": False,
        },
        # Current keyboard (IT, US, GB...), only with more than one layout
        # (with a single one zeta-keyboard prints nothing and Waybar hides
        # it). A click switches to the next one, like Alt+Shift; zeta-workspaces
        # updates it on change.
        "custom/keyboard": {
            "exec": "zeta-keyboard status", "return-type": "json",
            "interval": 300, "signal": 14,
            "on-click": "zeta-keyboard next", "tooltip": True,
        },
        # On-screen keyboard button, only on touch screens or when the
        # keyboard is always on (Settings › Accessibility); otherwise zeta-osk
        # prints a word that is not a file and Waybar hides it. Refreshed by
        # SIGRTMIN+16 (zeta-osk, after a change or a device plugged in or out).
        "image#osk": {
            "exec": "zeta-osk bar", "interval": 3600, "signal": 16, "size": 18,
            "tooltip": False, "on-click": "zeta-osk toggle",
        },
        # Do Not Disturb: a crossed-out bell only while it is on (otherwise
        # zeta-dnd prints nothing and Waybar hides it). Updated by zeta-dnd
        # and zeta-appearance (SIGRTMIN+15). Click: recent notifications;
        # right click: turn it off.
        "image#dnd": {
            "exec": "zeta-dnd bar", "interval": 300, "signal": 15, "size": 18,
            "tooltip": False, "on-click": "zeta-dnd history",
            "on-click-right": "zeta-dnd off",
        },
        # Microphone, camera (through PipeWire) or screen in use: Waybar's own
        # module, visible only then; it follows PipeWire's events (nothing
        # polled, no process of ours). Hover: which programs; click: Settings ›
        # Privacy, which also lists programs that open the camera directly (5.0)
        "privacy": {
            "icon-spacing": 6, "icon-size": 16, "transition-duration": 250,
            "modules": [{"type": "audio-in", "tooltip": True, "tooltip-icon-size": 20},
                        {"type": "screenshare", "tooltip": True, "tooltip-icon-size": 20}],
            "on-click": "zeta-settings privacy",
        },
        "image#launcher": {
            "exec": "echo $HOME/.config/zeta/launcher.svg",
            # The logo is the bar's identity element. It is a thin-line
            # drawing: at 20 it vanished, and even at 34 the lines dropped to
            # about one pixel and antialiasing washed them out. At 42 it is as
            # tall as the dock tiles and the lines stay sharp.
            "size": 42, "signal": 8, "tooltip": False, "on-click": "zeta-panel launcher",
        },
        # Minimized windows: one thumbnail per window next to the dock, as on
        # macOS (zeta-minimize takes a snapshot before hiding it). A slot with
        # no window has no image and Waybar does not show it. Updated at once
        # by zeta-minimize and zeta-workspaces (SIGRTMIN+9).
        "group/minimized": {"orientation": "horizontal",
                            "modules": ["image#minimized%d" % n for n in range(8)]},
        **{"image#minimized%d" % n: {
            # every slot is refreshed at once by signal 9; only the first
            # one also checks now and then that the windows still exist
            "exec": "zeta-windows preview %d" % n, "signal": 9, "interval": 300 if n == 0 else 3600,
            "size": int(size * 1.6), "tooltip": True,
            "on-click": "zeta-minimize restore-n %d" % n,
            "on-click-right": "zeta-minimize menu %d" % n,
            "on-click-middle": "zeta-windows close-n %d" % n,
        } for n in range(8)},
        "image#search": {
            "path": bar_icon("search.svg", "/usr/share/zeta/status/search.svg"),
            "size": 18, "tooltip": False, "on-click": "zeta-panel search",
        },
        # Workspaces: "hyprland/workspaces" is not used because, to switch to
        # one, it sends Hyprland the legacy syntax, which the Lua
        # configuration of Hyprland 0.55 rejects — clicking a number in the
        # bar did nothing. zeta-workspaces listens to Hyprland's events (no
        # continuous polling) and uses the correct syntax.
        "group/workspaces": {
            "orientation": "horizontal",
            "modules": ["custom/workspace%d" % n for n in (1, 2, 3)],
        },
        # Short commands that exit on their own, refreshed by the signal sent
        # by "zeta-workspaces listen". A module that stays running would be left
        # behind as a zombie process on every bar reload.
        **{"custom/workspace%d" % n: {
            "exec": "zeta-workspaces status %d" % n, "return-type": "json",
            # every workspace event sends the signal: the interval is only a
            # safety net (3 modules x 120 s were 90 Python starts an hour)
            "interval": 600, "signal": 10,
            "on-click": "zeta-workspaces go %d" % n, "tooltip": False,
        } for n in (1, 2, 3)},
        "group/dock": {"orientation": "horizontal", "modules": dock_modules},
        # the network: updated by NetworkManager when it changes (SIGRTMIN+13,
        # /etc/NetworkManager/dispatcher.d/90-zeta-bar); the long interval
        # is only a safety net
        "image#net": {"exec": "zeta-status net", "interval": 300, "signal": 13, "size": 18,
                      "tooltip": False, "on-click": "zeta-panel network"},
        # The volume is updated through a signal (zeta-volume sends it as soon
        # as it changes), not by rereading the state every 2 seconds: the
        # periodic read remains only as a safety net (and catches a volume
        # changed by another program, which sends no signal).
        "image#vol": {"exec": "zeta-status vol", "interval": 120, "signal": 11,
                      "size": 18,
                      "tooltip": False, "on-click": "zeta-panel audio",
                      "on-scroll-up": "zeta-volume up",
                      "on-scroll-down": "zeta-volume down"},
        # the battery: refreshed at once by SIGRTMIN+17, which udev sends on
        # every power_supply change (charger in or out, a new level:
        # 80-zeta-events.rules, /usr/libexec/zeta-device-event); the two
        # minutes are only a safety net (zeta-status starts no other process)
        "image#bat": {"exec": "zeta-status bat", "interval": 120, "signal": BATTERY_SIGNAL, "size": 20,
                      "tooltip": False, "on-click": "zeta-panel control"},
        "image#power": {"path": bar_icon("power.svg", "/usr/share/zeta/status/power.svg"),
                        "size": 18,
                        "tooltip": False, "on-click": "zeta-panel power"},
        "clock": {
            # Settings › Date & Time: 24-hour clock and date below the time
            # (files clock-24h and clock-date, on unless set to "0")
            "format": "<span weight='500'>{0:" + ("%H:%M" if _clock_pref("clock-24h") else "%I:%M %p")
                      + "}</span>" + ("\n<span size='8.5pt' foreground='#8A8A8E'>{0:L"
                                      + short_date + "}</span>" if _clock_pref("clock-date") else ""),
            "locale": _clock_locale(), "justify": "right",
            "tooltip-format": "<span size='11pt'>{0:L" + long_date
                              + "}</span>\n\n<tt>{calendar}</tt>",
            # the month takes the tooltip text color (the theme ink, style.css);
            # "today" in the accent comes from the include above
            "calendar": {"mode": "month", "weeks-pos": "",
                         "format": {"months": "<b>{}</b>",
                                    "weekdays": "<span color='#8A8A8E'>{}</span>"}},
            "on-click": "zeta-panel control",
        },
    }
    cfg.update(images)
    return cfg


def reload_waybar() -> None:
    """Hot-reload Waybar through zeta-bar: one reload at a time, then a
    check that only one bar is left (back-to-back SIGUSR2 reloads sometimes
    duplicated it). Does not wait: returns immediately; GLib reaps the exit,
    so zeta-panels keeps no zeta-bar zombie."""
    try:
        if spawn_reaped(["zeta-bar", "reload"]) is None:
            raise OSError("zeta-bar")
    except OSError:
        try:   # zeta-bar missing (old system): reload directly
            out = subprocess.run(["pgrep", "-x", "waybar"], capture_output=True, text=True, timeout=5)
            for pid in out.stdout.split()[:1]:
                os.kill(int(pid), signal.SIGUSR2)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass


def apply_if_changed() -> bool:
    """Regenerate the bar only if the result differs from the current one
    (changed icons, removed apps): no needless Waybar reloads."""
    try:
        current = WAYBAR.read_text()
        current = json.loads(current[current.index("{"):])
    except (OSError, ValueError):
        current = None
    if current == json.loads(json.dumps(render_config(load_dock()))):
        return False
    return apply()


def write_style() -> bool:
    """dock.css (spacing), rewritten only when it changes. It always exists
    after an apply: style.css imports it."""
    text = render_style(spacing())
    try:
        if STYLE.read_text() == text:
            return False
    except OSError:
        pass
    try:
        STYLE.parent.mkdir(parents=True, exist_ok=True)
        from system import atomic_write
        atomic_write(STYLE, text)
    except OSError:
        return False
    return True


def write_clock_colors() -> None:
    """The calendar "today" in the accent: zeta-dock-state writes it (zeta-accent
    calls it too, so a new accent reaches the clock without regenerating the bar)."""
    run(["zeta-dock-state", "clock"], timeout=5)


def apply(dock: list[dict] | None = None, reload: bool = True) -> bool:
    """Generate config.jsonc from the dock (or from dock.json) and reload Waybar.

    With reload=False the bar is not touched: for callers that reload only
    once at the end (two back-to-back reloads crash Waybar)."""
    if dock is None:
        dock = load_dock()
    cfg = render_config(dock)
    WAYBAR.parent.mkdir(parents=True, exist_ok=True)
    # what the configuration points to is in place before it is
    write_dot_templates([shlex.split(v["exec"])[1] for k, v in cfg.items()
                         if k.startswith("image#dock")
                         and str(v.get("exec", "")).startswith("zeta-dock-state ")])
    write_style()
    write_clock_colors()
    header = ("// ZETA RAYS — bottom bar with dock (generated by zeta-dock;\n"
              "// customize it in Settings › Dock, do not edit by hand)\n")
    try:
        from system import atomic_file
        with atomic_file(WAYBAR) as f:
            f.write(header)
            json.dump(cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
    except OSError:
        return False
    if reload:
        reload_waybar()
    return True
