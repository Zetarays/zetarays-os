# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities taken over from the old recognizer (5.0).

Until 4.5 a second engine (intelligence/intents.py + actions.py) answered
the few requests the agent did not know. Those requests now live here, with
the agent's verification, and the old engine is gone:

  screen_off()                 turns the screens off now (no lock, no sleep);
                               verified with Hyprland's monitor state
  system_info()                system, version, kernel, processor, memory,
                               graphics and the computer's name
  uptime()                     how long the computer has been on
  search_web(query, engine?)   opens the browser on a web search: DuckDuckGo,
                               or Google, YouTube, Wikipedia when named
  how_to(topic)                a definite answer about where something is or
                               how to do it (the Trash, the wallpaper, the
                               folders...): it runs nothing

The old engine's other requests map to existing capabilities: the battery,
the volume, the CPU, the memory and the disk (system_status, set_volume),
the IP address (network_status), the date (current_time), searching inside
files (find_in_files), what is using the computer (list_processes), the
open windows (list_running_applications), opening a website (open_url),
the System Monitor and Security (open_application).

understand_first() runs before the file rules («search google for cats» is
a web search, not a file called «google for cats»); understand_last() runs
after every other rule, where the old recognizer used to run, so it never
takes a request the agent already understands. Language data: the
"system" part of i18n-data/settings.json.
"""
from __future__ import annotations

import os
import platform
import re
import socket
import time
from urllib.parse import quote_plus

from i18n import language, ntr, tr
from i18n_data import load

from . import state as S
from .capabilities import Outcome, capabilities

_W = load("settings")["system"]
_WEB = [re.compile(p) for p in _W["web_search"]]
_WEB_FILLER = re.compile(_W["web_query_filler"])
_SHOP_ARTICLE = re.compile(_W["shop_article"])
_FIND = [re.compile(p) for p in _W["find_in_files"]]
_HOW = [(re.compile(p), key) for p, key in _W["how_to"]]
_SCREEN_OFF = re.compile(_W["screen_off"])
_SYSTEM_INFO = re.compile(_W["system_info"])
_UPTIME = re.compile(_W["uptime"])
_CONSUMING = re.compile(_W["consuming"])
_WINDOWS = re.compile(_W["windows"])
_QUESTION = re.compile(_W["question"])
_CREATOR = re.compile(_W["creator"])

# The answer to «who made you?»: fixed, never left to the model.
CREATOR = "Francesco Megna"

ENGINES = {
    "duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q=%s"),
    "google": ("Google", "https://www.google.com/search?q=%s"),
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query=%s"),
    "wikipedia": ("Wikipedia", "https://{lang}.wikipedia.org/w/index.php?search=%s"),
    "amazon": ("Amazon", "https://{site}/s?k=%s"),
    "ebay": ("eBay", "https://{site}/sch/i.html?_nkw=%s"),
}
# A shop's own site for the language ZETA is shown in (the search address is
# the same on each); the .com site otherwise.
SHOP_SITES = {
    "amazon": {"it": "www.amazon.it", "de": "www.amazon.de", "fr": "www.amazon.fr", "es": "www.amazon.es",
               "nl": "www.amazon.nl", "pl": "www.amazon.pl", "sv": "www.amazon.se", "tr": "www.amazon.com.tr",
               "ja": "www.amazon.co.jp", "pt": "www.amazon.com.br", "": "www.amazon.com"},
    "ebay": {"it": "www.ebay.it", "de": "www.ebay.de", "fr": "www.ebay.fr", "es": "www.ebay.es",
             "nl": "www.ebay.nl", "pl": "www.ebay.pl", "": "www.ebay.com"},
}


# ================================================================ screen off
def _monitors_on() -> list[bool]:
    return [bool(m.get("dpmsStatus", True)) for m in (S.hypr_json("monitors") or []) if isinstance(m, dict)]


@capabilities("screen_off", "Turns the screen off now, without locking or suspending (any key turns it back on).",
              {})
def screen_off(args):
    if not S.desktop_active():
        return Outcome(False, tr("This isn't available outside the desktop."))
    if not S.dispatch('hl.dsp.dpms({ action = "off" })'):
        return Outcome(False, tr("Hyprland didn't accept the command."))
    if S.wait(lambda: not any(_monitors_on()), 2):
        return Outcome(True, tr("Screen off: press any key to turn it back on."))
    return Outcome(False, tr("I couldn't turn off the screen."))


# ================================================================ system information
def _cpu_model() -> str:
    """The processor's name: /proc/cpuinfo on PCs, lscpu on ARM (where
    /proc/cpuinfo has no model name), else the board's name."""
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.lower().startswith(("model name", "hardware")) and ":" in line:
                    return re.sub(r"\s+", " ", line.split(":", 1)[1]).strip()
    except OSError:
        pass
    vendor = model = ""
    _rc, out, _e = S.run(["lscpu"], timeout=5, c_locale=True)
    for line in out.splitlines():
        key, _, value = line.partition(":")
        value = value.strip()
        if key.strip() == "Vendor ID" and not vendor:
            vendor = value
        elif key.strip() == "Model name" and value not in ("", "-") and not model:
            model = value
    if model:
        return "%s %s" % (vendor, model) if vendor and vendor not in model else model
    try:
        with open("/sys/firmware/devicetree/base/model") as f:
            board = f.read().strip("\x00 \n")
        if board:
            return board
    except OSError:
        pass
    return vendor                       # a virtual machine may report only the maker


def _memory_total_gb() -> float:
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1e6
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def _graphics_cards() -> list[str]:
    """Display controllers as lspci names them (none on boards without PCI)."""
    cards = []
    _rc, out, _e = S.run(["lspci"], timeout=5, c_locale=True)
    for line in out.splitlines():
        m = re.match(r"\S+ (?:VGA compatible controller|3D controller|Display controller): (.+)", line)
        if m:
            cards.append(re.sub(r"\s*\(rev [0-9a-f]+\)$", "", m.group(1)))
    return cards[:3]


def _os_release(path="/etc/os-release") -> dict:
    info = {}
    try:
        with open(path) as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    info[k] = v.strip('"')
    except OSError:
        pass
    return info


@capabilities("system_info", "Information about this computer: system version, kernel, processor, memory, "
              "graphics card and the computer's name.", {}, risk="read")
def system_info(args):
    info = _os_release()
    lines = [
        ("OS:", info.get("PRETTY_NAME", "ZETA RAYS OS")),
        (tr("Version:"), info.get("VERSION_ID") or "?"),
        (tr("Architecture:"), platform.machine()),
        ("Kernel:", "Linux %s" % platform.release()),
        (tr("Computer name:"), socket.gethostname()),
    ]
    cpu = _cpu_model()
    if cpu:
        lines.append(("CPU:", "%s (%d %s)" % (cpu, os.cpu_count() or 1, tr("threads"))))
    mem = _memory_total_gb()
    if mem:
        lines.append((tr("Memory:"), "%.1f GB" % mem))
    for gpu in _graphics_cards():
        lines.append((tr("Graphics:"), gpu))
    width = max(15, max(len(k) for k, _v in lines) + 2)
    return Outcome(True, "\n".join(k.ljust(width) + v for k, v in lines))


# ================================================================ uptime
def _duration(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 1440)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if days:
        parts.append(ntr("{n} day", "{n} days", days).format(n=days))
    if hours:
        parts.append(ntr("{n} hour", "{n} hours", hours).format(n=hours))
    if minutes or not parts:
        parts.append(ntr("{n} minute", "{n} minutes", minutes).format(n=minutes))
    if len(parts) == 1:
        return parts[0]
    return tr("{list} and {last}").format(list=", ".join(parts[:-1]), last=parts[-1])


def _uptime_seconds(path="/proc/uptime") -> float | None:
    try:
        with open(path) as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


@capabilities("uptime", "How long the computer has been on.", {}, risk="read")
def uptime(args):
    up = _uptime_seconds()
    if up is None:
        return Outcome(False, tr("I can't read how long the computer has been on."))
    since = time.localtime(time.time() - up)
    return Outcome(True, tr("The computer has been on for {time} (since {since}).").format(
        time=_duration(up), since="%02d:%02d" % (since.tm_hour, since.tm_min)), {"seconds": up})


# ================================================================ web search in the browser
def search_url(query: str, engine: str = "duckduckgo") -> str:
    name, url = ENGINES.get(engine, ENGINES["duckduckgo"])
    sites = SHOP_SITES.get(engine, {})
    site = sites.get(language(), sites.get(""))
    return url.replace("{lang}", language()).replace("{site}", site or "") % quote_plus(query)


@capabilities("search_web", "Opens the browser on a web search (DuckDuckGo, or Google, YouTube, Wikipedia, "
              "Amazon, eBay when the user names it).",
              {"query": "what to search for",
               "engine": "google, youtube, wikipedia, amazon, ebay or duckduckgo (optional)"},
              ["query"])
def search_web(args):
    query = " ".join(str(args.get("query") or "").split()).strip(" .?!«»\"'“”")
    if not query:
        return Outcome(False, tr("What should I search for?"))
    engine = _W["engines"].get(S.norm(str(args.get("engine") or "")), "duckduckgo")
    from . import capabilities as C
    r = C.open_url({"url": search_url(query, engine)})
    if not r.ok:
        return r
    return Outcome(True, tr("I opened the search for “{query}” on {engine}.").format(
        query=query, engine=ENGINES[engine][0]), {"engine": engine})


# ================================================================ definite answers
def _answers() -> dict:
    return {
        "trash_restore": tr("Deleted files go to the Trash. To get one back: double-click the Trash icon on the "
                            "desktop, then right-click the file and choose Restore. It goes back where it was."),
        "trash_empty": tr("Right-click the Trash icon on the desktop, then Empty Trash. "
                          "Or tell me “empty the trash”: I'll ask you to confirm and empty it for you."),
        "trash": tr("The Trash is on the desktop, at the top left: double-click to open it. "
                    "Or tell me “open the trash”."),
        "wallpaper": tr("Settings › Appearance › Wallpaper: click one of the ZETA RAYS wallpapers, Solid color "
                        "for any color you like, or Choose… for your own image. Colors, just below, has "
                        "the palette and gradients. "
                        "Or tell me “set the Obsidian blue wallpaper” or “set the sage green wallpaper”."),
        "accent": tr("Settings › Appearance › Accent Color: blue, red, green, purple, white, or + to pick your "
                     "own. It changes the whole interface at once. Or tell me “make the accent color red”."),
        "theme": tr("Settings › Appearance › Theme: Dark or Light. Or tell me “open appearance settings”."),
        "dock_autohide": tr("The bar with the Dock always stays visible: it has no automatic hiding. You can move "
                            "it to the top or the bottom: tell me “move the bar to the top”."),
        "bar": tr("The bar is at the bottom: on the left the ZETA RAYS symbol (the app list) and the "
                  "workspaces 1 2 3, in the middle the dock with your apps, on the right search, network, "
                  "volume, clock and power. Position and apps can be changed in Settings › Dock."),
        "terminal": tr("The terminal is in the dock at the bottom: the icon with the >_ symbol. "
                       "Or tell me “open the terminal” and I'll open it."),
        "browser": tr("The browser is Firefox: in the dock at the bottom, the globe icon. "
                      "Or tell me “open the browser” and I'll open it."),
        "files": tr("The file manager is in the dock at the bottom: the folder icon. You can also open it by "
                    "double-clicking Home on the desktop. Or tell me “open the file manager”."),
        "settings": tr("Settings is in the dock at the bottom: the icon with the sliders. Or right-click the "
                       "desktop › Customize, or tell me “open settings”."),
        "editor": tr("The text editor is in the dock at the bottom: the pencil icon. Or tell me “open the editor”."),
        "calculator": tr("The Calculator is in the app list: click the ZETA RAYS symbol at the bottom left, "
                         "then Calculator. Or tell me “open the calculator”."),
        "monitor": tr("The system monitor is in the dock at the bottom: the speedometer icon. "
                      "Or tell me “open the monitor”."),
        "printers": tr("Settings › Printers: network printers are found automatically, USB printers as soon "
                       "as you plug them in."),
        "open_file": tr("Double-click the file, in the file manager or on the desktop: it opens with the right app. "
                        "PDFs and documents in the viewer, photos and images in the image viewer, video and music "
                        "in the player, zip, rar and 7z in the archive manager. Or tell me “open the file” "
                        "followed by its name and I'll find it and open it."),
        "documents": tr("The Documents folder is inside Home: double-click Home on the desktop, then Documents. "
                        "Or tell me “open documents”."),
        "downloads": tr("Downloaded files are in the Downloads folder, inside Home. Or tell me “open downloads”."),
        "pictures": tr("The Pictures folder is inside Home. Or tell me “open pictures”."),
        "music": tr("The Music folder is inside Home. Or tell me “open music”."),
        "videos": tr("The Videos folder is inside Home. Or tell me “open videos”."),
        "home": tr("Home is your personal folder: you'll find it on the desktop, at the top left. Inside are "
                   "Documents, Pictures, Music, Downloads and Videos. Or tell me “open home”."),
    }


@capabilities("how_to", "A definite answer about where something is on this system or how to do it "
              "(it runs nothing).", {"topic": "the topic key"}, ["topic"], risk="read")
def how_to(args):
    text = _answers().get(str(args.get("topic") or ""))
    if not text:
        return Outcome(False, tr("I have no ready answer about that."))
    return Outcome(True, text)


@capabilities("about_creator", "Who created ZETA (a fixed answer; it runs nothing).", {}, [], risk="read")
def about_creator(_args):
    return Outcome(True, tr("My creator is {name}.").format(name=CREATOR))


# ================================================================ local understanding
def understand_first(t: str):
    """«search google for cats», «search youtube for cats»: a web search in
    the browser (before the file rules would take it for a file name)."""
    t = (t or "").strip(" .,:;!?")
    if _CREATOR.fullmatch(t):
        return "about_creator", {}
    for rx in _WEB:
        m = rx.fullmatch(t)
        if m:
            engine = _W["engines"].get(m.group("engine"), "duckduckgo")
            from .music_streaming import music_request
            if music_request(m.group("engine"), t):
                return None                # "play lofi on youtube": music (cap_media.py)
            query = _WEB_FILLER.sub("", m.group("q").strip()) or m.group("q").strip()
            if engine in SHOP_SITES:
                query = _SHOP_ARTICLE.sub("", query) or query
            return "search_web", {"query": query, "engine": engine}
    return None


def understand_last(t: str):
    """What only the old recognizer understood; called after every other
    rule (as the old recognizer was), never for «what is …» questions."""
    from .understanding import is_definition_question
    t = (t or "").replace("’", "'").strip(" .,:;!?")
    if not t or is_definition_question(t):
        return None
    if _SCREEN_OFF.fullmatch(t):
        return "screen_off", {}
    for rx in _FIND:
        m = rx.fullmatch(t)
        if m:
            return "find_in_files", {"text": m.group(1).strip(" ?")}
    if _UPTIME.search(t):
        return "uptime", {}
    if _SYSTEM_INFO.search(t):
        return "system_info", {}
    if _CONSUMING.search(t):
        return "list_processes", {"by": "cpu"}
    if _WINDOWS.fullmatch(t):
        return "list_running_applications", {}
    if _QUESTION.search(t):
        for rx, key in _HOW:
            if rx.search(t):
                return "how_to", {"topic": key}
    return None
