# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › Privacy (5.0).

Three groups:

  - Microphone, Camera and Screen: the programs using them now. The bar
    shows a sign while one is in use (Waybar's own "privacy" module, which
    follows PipeWire's streams: system/dock.py); a click on it opens this
    page. Read when the page is shown: pw-dump for the PipeWire streams, and
    the programs of this user that hold a camera device (/dev/video*) open
    directly, which PipeWire, and so the bar, does not see.
  - ZETA Guest Mode: the switch of intelligence/guest.py.
  - What Leaves This Computer: everything the system and ZETA send on the
    internet by themselves, generated from the real switches and states
    (gather() reads them, model() turns them into rows; both are tested by
    tools/tests/test_privacy.py, model() without GTK). No personal data and
    no paths are shown: not the town, not the feeds the user added (only
    how many), not a file name.

GTK is imported only by PrivacyPage(), so the pure part loads anywhere.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from i18n import ntr, tr
from i18n_data import load
from system import run

ON, OFF, ASKED = "on", "off", "asked"

# the setting keys the page writes (the same ones Settings › AI and the
# Monitor write: intelligence/websearch.py, monitor/geo.py)
SWITCH_WEB = "web_lookup"
SWITCH_DDG = "web_lookup_ddg"
SWITCH_MAP = "geolocation"
SWITCH_GREETING_WEATHER = "greeting_weather"   # core/greeting.py's "weather"
SWITCH_ANTIVIRUS = "antivirus_updates"         # the timer, through ANTIVIRUS_HELPER

LIVE_MEDIUM = "/run/live/medium"
ZETA_SOURCE = "/usr/share/zeta-rays-release/zeta-rays.sources"
FRESHCLAM_TIMER = "clamav-freshclam-once.timer"
ANTIVIRUS_HELPER = "/usr/libexec/zeta-antivirus-updates"
MCP_TOKEN = os.path.expanduser("~/.config/zeta/mcp-token")   # intelligence/agent/mcp_server.TOKEN_PATH

_D = load("privacy")
_CAMERA = re.compile(_D["camera_nodes"])
_SCREEN = re.compile(_D["screen_nodes"])
_VIDEO_DEV = re.compile(r"^/dev/video\d+$")
# PipeWire itself holds the camera device for the programs it serves: those
# programs are its streams, already listed
_MEDIA_DAEMONS = {"pipewire", "wireplumber", "pipewire-pulse"}


# ======================================================== what leaves the computer
@dataclass
class Item:
    key: str
    title: str
    state: str                     # ON, OFF, ASKED (only when the user asks)
    where: str                     # where it goes: sites, never a user path
    what: str                      # what is sent
    switch: str = ""               # a switch shown on the row (SWITCH_*)
    link: str = ""                 # else a Settings page that has the switch
    sensitive: bool = True


@dataclass
class Section:
    title: str
    items: list = field(default_factory=list)


def state_text(state: str) -> str:
    return {ON: tr("On"), OFF: tr("Off"), ASKED: tr("Only when you ask")}.get(state, state)


def _host(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def gather() -> dict:
    """The real switches and states, read from the settings files and the
    system (call it in a thread: it runs apt-config, systemctl, timedatectl).
    Every value that cannot be read is None: its row says so or is left out."""
    from intelligence import websearch
    from intelligence.registry import load_settings
    settings = load_settings()
    facts = {"web": websearch.enabled(settings), "ddg": bool(settings.get(websearch.SETTING_DDG)),
             "live": os.path.isdir(LIVE_MEDIUM), "zeta_source": os.path.exists(ZETA_SOURCE),
             "weather": None, "feeds": [], "feeds_added": 0}
    try:
        weather = load("weather")["service"]
        facts["weather"] = (weather["name"], weather["site"])
    except (KeyError, TypeError, OSError, ValueError):
        pass
    try:
        from i18n import language
        from intelligence.sources import news
        chosen = news.chosen(settings, "it" if language() == "it" else "en")
        facts["feeds"] = [(f.name, _host(f.url)) for f in chosen if not f.added]
        facts["feeds_added"] = sum(1 for f in chosen if f.added)
    except Exception:  # noqa: BLE001 - the page still lists the rest
        pass
    try:
        from system import software_update as su
        facts["auto_updates"] = su.auto_updates_enabled() if su.auto_updates_supported() else None
        facts["reminder"] = su.reminder_enabled()
    except Exception:  # noqa: BLE001 - no PackageKit bindings: rows without a state
        facts["auto_updates"], facts["reminder"] = None, None
    facts["antivirus"] = (None if not shutil.which("freshclam")
                          else (not facts["live"] and _systemctl_enabled(FRESHCLAM_TIMER)))
    facts["antivirus_switch"] = os.access(ANTIVIRUS_HELPER, os.X_OK)
    try:
        from core import greeting
        facts["greeting_on"] = greeting.load_settings()["enabled"]
        facts["greeting_weather"] = greeting.fetches_weather()
    except Exception:  # noqa: BLE001 - the page still lists the rest
        facts["greeting_on"] = facts["greeting_weather"] = False
    facts["mcp"] = os.path.exists(MCP_TOKEN)
    facts["clock"] = _ntp()
    try:
        from monitor import geo
        facts["map"] = geo.enabled()
    except Exception:  # noqa: BLE001
        facts["map"] = None
    facts["suricata"] = bool(shutil.which("suricata"))
    try:
        # the web filter of parental controls: only the services chosen,
        # never which accounts (/etc/zeta/family.json, readable by all)
        from system import family
        facts["family_dns"] = sorted({family.DNS[r["dns"]]["name"]
                                      for r in family.load()["users"].values() if r.get("dns") in family.DNS})
    except Exception:  # noqa: BLE001 - the page still lists the rest
        facts["family_dns"] = []
    return facts


def _out(cmd, timeout=5) -> str:
    """The output of a system tool, in English (system.run)."""
    return run(cmd, timeout=timeout, c_locale=True).strip()


def _systemctl_enabled(unit: str) -> bool:
    return _out(["systemctl", "is-enabled", unit]) in ("enabled", "static", "enabled-runtime")


def _ntp():
    value = _out(["timedatectl", "show", "-p", "NTP", "--value"])
    return {"yes": True, "no": False}.get(value)


def _feeds_where(facts: dict) -> str:
    names = ["%s (%s)" % (n, h) if h and h.casefold() != n.casefold() else n
             for n, h in facts.get("feeds") or []]
    added = int(facts.get("feeds_added") or 0)
    if added:
        names.append(ntr("{n} feed you added", "{n} feeds you added", added).format(n=added))
    return ", ".join(names) if names else tr("No feed chosen")


def model(facts: dict) -> list:
    """[Section] of what leaves the computer, from gather()'s facts."""
    web = bool(facts.get("web"))
    follows = ASKED if web else OFF
    archive = tr("The servers of the software archive")
    sites = ["Wikipedia"] + (["DuckDuckGo"] if facts.get("ddg") else []) + ["ArchWiki"]
    zeta = Section("ZETA", [
        Item("web", tr("Search the web for current information"), ON if web else OFF,
             ", ".join(sites),
             tr("Only questions about facts, people, things and ideas, current facts (news, prices, "
                "versions) or Linux commands, shortened to their key words: never the chat, never "
                "your files"), switch=SWITCH_WEB),
        Item("ddg", tr("Also ask DuckDuckGo"), ON if (web and facts.get("ddg")) else OFF,
             "api.duckduckgo.com", tr("The same shortened question"), switch=SWITCH_DDG,
             sensitive=web),
    ])
    if facts.get("weather"):
        name, site = facts["weather"]
        zeta.items.append(Item("weather", tr("Weather"), follows, "%s (%s)" % (name, site),
                               tr("The name of the town and its position, rounded to about a "
                                  "kilometer, when you ask about the weather or tell ZETA the town "
                                  "you live in"), link="ai"))
        from core.greeting import weather_subtitle
        zeta.items.append(Item("greeting_weather", tr("Weather in the morning greeting"),
                               ON if (web and facts.get("greeting_weather")) else OFF,
                               "%s (%s)" % (name, site), weather_subtitle(),
                               switch=SWITCH_GREETING_WEATHER,
                               sensitive=web and bool(facts.get("greeting_on"))))
    zeta.items += [
        Item("news", tr("News"), follows, _feeds_where(facts),
             tr("One request to each feed, when you ask for the news"), link="ai"),
        Item("pages", tr("Web pages you ask ZETA to read"), follows, tr("Only the address you give"),
             tr("One request for the page itself"), link="ai"),
        Item("download", tr("Files you ask ZETA to download"), ASKED, tr("Only the address you give"),
             tr("One request for the file, never to your own network unless you wrote its address")),
        Item("facts", tr("Facts about people, places, films and works"), follows, "www.wikidata.org",
             tr("The name you ask about and the language of the question"), link="ai"),
        Item("dictionary", tr("Meanings and synonyms of words"), follows, "it.wiktionary.org, en.wiktionary.org",
             tr("Only the word you ask about"), link="ai"),
        Item("books", tr("Books"), follows, "openlibrary.org",
             tr("The title or the author you ask about, and the language of the question"), link="ai"),
        Item("rates", tr("Exchange rates"), follows, "www.ecb.europa.eu",
             tr("Nothing but the request: at most once a day, the euro reference rates"), link="ai"),
        Item("models", tr("Downloading a model"), ASKED, tr("registry.ollama.ai and its download servers"),
             tr("The name of the model"), link="ai"),
        Item("encyclopedia", tr("Downloading the offline encyclopedia"), ASKED,
             tr("download.kiwix.org and a mirror near you"),
             tr("The name of the edition (language and size)"), link="ai"),
        Item("mcp", tr("Other apps that use ZETA's hands"), ON if facts.get("mcp") else OFF,
             tr("Apps on this computer that you connected"),
             tr("The names and the texts of the window in front, and how ZETA's work is going. What "
                "the app does with them, even sending them on the internet, is up to it"), link="ai"),
    ]
    system = Section(tr("System"))
    auto = facts.get("auto_updates")
    if auto is not None:
        system.items.append(Item("auto_updates", tr("Install security updates automatically"),
                                 ON if auto else OFF, archive,
                                 tr("Once a day: the list of updates and the security fixes to "
                                    "download"), link="software-update"))
    if facts.get("reminder") is not None:
        system.items.append(Item("reminder", tr("Weekly reminder"), ON if facts["reminder"] else OFF,
                                 archive, tr("Once a week: the list of updates. Nothing is installed"),
                                 link="software-update"))
    system.items.append(Item("updates", tr("Checking for updates and installing apps"), ASKED,
                             archive + (", zetarays.org" if facts.get("zeta_source") else ""),
                             tr("The names of the packages to download"), link="software-update"))
    system.items.append(Item("flatpak", tr("Installing a Flatpak app"), ASKED, "dl.flathub.org",
                             tr("The names of the apps to download")))
    system.items.append(Item("recovery", tr("Downloading a recovery image"), ASKED,
                             "download.zetarays.org",
                             tr("Requests for the list of images and the image itself"),
                             link="recovery"))
    if facts.get("antivirus") is not None:
        system.items.append(Item("antivirus", tr("Antivirus signatures"),
                                 ON if facts["antivirus"] else OFF, "database.clamav.net",
                                 tr("Once a day, the download of the new signatures. ClamAV also "
                                    "sends its version, the type of processor and a random number "
                                    "it made the first time it ran"),
                                 switch=SWITCH_ANTIVIRUS if facts.get("antivirus_switch") else "",
                                 sensitive=not facts.get("live")))
    if facts.get("clock") is not None:
        system.items.append(Item("clock", tr("Set the time automatically"),
                                 ON if facts["clock"] else OFF, tr("A public time server"),
                                 tr("A request for the time, nothing about you"), link="datetime"))
    if facts.get("map") is not None:
        system.items.append(Item("map", tr("Map in the System Monitor"), ON if facts["map"] else OFF,
                                 "ipwho.is",
                                 tr("The public address of this computer and of the computers it "
                                    "is connected to, while the Monitor is open"), switch=SWITCH_MAP))
    if facts.get("suricata"):
        system.items.append(Item("suricata", tr("Network monitoring rules"), ON,
                                 "rules.emergingthreats.net", tr("Only the download of the rules"),
                                 link="watch"))
    if facts.get("family_dns"):
        system.items.append(Item("family_dns", tr("Web filter of parental controls"), ON,
                                 ", ".join(facts["family_dns"]),
                                 tr("The names of the sites a controlled account visits"),
                                 link="screen-time"))
    return [zeta, system]


def subtitle(item: Item) -> str:
    return "\n".join((state_text(item.state),
                      tr("To: {where}").format(where=item.where),
                      tr("Sent: {what}").format(what=item.what)))


# ======================================================== microphone, camera, screen
MICROPHONE, CAMERA, SCREEN, VIDEO, CAMERA_DIRECT = "microphone", "camera", "screen", "video", "camera-direct"
PLAYBACK = "playback"        # a recording of what the computer plays (stream.capture.sink), e.g. live captions


def kind_text(kind: str) -> str:
    return {MICROPHONE: tr("Microphone"), CAMERA: tr("Camera"), SCREEN: tr("Screen sharing"),
            VIDEO: tr("Camera or screen sharing"),
            CAMERA_DIRECT: tr("Camera (not shown in the bar)"),
            PLAYBACK: tr("What the computer plays")}.get(kind, kind)


def program_name(props: dict) -> str:
    """The name the bar shows too: application.name, else node.name."""
    for key in ("application.name", "node.name"):
        value = props.get(key)
        if isinstance(value, str) and value.strip():
            value = value.strip()
            return value[:1].upper() + value[1:]
    return tr("Unknown program")


def _truthy(value) -> bool:
    return value is True or str(value).lower() == "true"


def _video_kind(stream: dict, sources: list) -> str:
    words = " ".join(str(p.get(k, "")) for p in sources + [stream]
                     for k in ("node.name", "node.description", "node.nick", "media.role",
                               "device.api", "application.name", "media.name", "target.object"))
    if _SCREEN.search(words):
        return SCREEN
    if _CAMERA.search(words):
        return CAMERA
    return VIDEO


def in_use(objects, holders=()) -> list:
    """[(program, kind)] from pw-dump's objects and the names of the
    programs holding a camera device open (video_holders()). Monitor
    streams (level meters) do not count, as in the bar."""
    nodes, links = {}, {}
    for o in objects or []:
        if not isinstance(o, dict):
            continue
        info = o.get("info") or {}
        if o.get("type") == "PipeWire:Interface:Node":
            nodes[o.get("id")] = info.get("props") or {}
        elif o.get("type") == "PipeWire:Interface:Link":
            links.setdefault(info.get("input-node-id"), []).append(info.get("output-node-id"))
    rows = []
    for nid, props in nodes.items():
        cls = props.get("media.class")
        if cls == "Stream/Input/Audio":
            if _truthy(props.get("stream.monitor")):
                continue
            kind = PLAYBACK if _truthy(props.get("stream.capture.sink")) else MICROPHONE
        elif cls == "Stream/Input/Video":
            kind = _video_kind(props, [nodes[s] for s in links.get(nid, []) if s in nodes])
        else:
            continue
        rows.append((program_name(props), kind))
    seen = {name.casefold() for name, _k in rows}
    for name in holders:
        if name and name.casefold() not in seen and name not in _MEDIA_DAEMONS:
            rows.append((name[:1].upper() + name[1:], CAMERA_DIRECT))
            seen.add(name.casefold())
    return sorted(set(rows), key=lambda r: (r[0].casefold(), r[1]))


def pw_objects() -> list:
    try:
        data = json.loads(_out(["pw-dump", "--no-colors"], timeout=5) or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def video_holders(proc: str = "/proc") -> list:
    """The names of this user's programs that have a camera device open
    (only the user's own processes can be read: that is enough)."""
    names = []
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return names
    for pid in pids:
        fd_dir = os.path.join(proc, pid, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(os.path.join(fd_dir, fd))
            except OSError:
                continue
            if _VIDEO_DEV.match(target):
                try:
                    with open(os.path.join(proc, pid, "comm"), encoding="utf-8") as f:
                        names.append(f.read().strip())
                except OSError:
                    pass
                break
    return names


def guest_subtitle(active: bool, since: float | None) -> str:
    if not active:
        return tr("Off")
    if since:
        return tr("On since {time}: it ends with this switch, at logout or at restart").format(
            time=time.strftime("%H:%M", time.localtime(since)))
    return tr("On: it ends with this switch, at logout or at restart")


# ======================================================== the page
def PrivacyPage():  # noqa: N802 - zeta-settings builds pages by class name
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from intelligence import guest
    from ui.page_tools import bg, run_quiet, toast

    page = Adw.PreferencesPage()
    state = {"busy": False, "rows": {"use": [], "zeta": [], "system": []}}

    def clear(group, key):
        for row in state["rows"][key]:
            group.remove(row)
        state["rows"][key] = []

    def add(group, key, row):
        group.add(row)
        state["rows"][key].append(row)

    # --- microphone, camera, screen
    use = Adw.PreferencesGroup(
        title=tr("Microphone, Camera and Screen"),
        description=tr("While a program uses the microphone or the camera, or shares the screen, a "
                       "sign appears in the bar. Click it to see which program."))
    again = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                       tooltip_text=tr("Refresh"), css_classes=["flat"])
    use.set_header_suffix(again)
    page.add(use)

    def show_use(rows):
        clear(use, "use")
        if isinstance(rows, Exception) or not rows:
            add(use, "use", Adw.ActionRow(title=tr("Nothing is using them now")))
            return
        for name, kind in rows:
            row = Adw.ActionRow(title=name, subtitle=kind_text(kind))
            row.add_prefix(Gtk.Image.new_from_icon_name(
                "audio-input-microphone-symbolic" if kind == MICROPHONE else
                "audio-speakers-symbolic" if kind == PLAYBACK else
                "video-display-symbolic" if kind == SCREEN else "camera-web-symbolic"))
            add(use, "use", row)

    def read_use():
        bg(lambda: in_use(pw_objects(), video_holders()), show_use)
    again.connect("clicked", lambda _b: read_use())

    # --- guest mode
    g = Adw.PreferencesGroup(
        title=tr("ZETA Guest Mode"),
        description=tr("For when someone else uses the computer. ZETA still answers, but does not "
                       "read or keep memories, reminders, notes, answers from your documents or the "
                       "list of what she did. It is not a lock: anyone at the computer can turn it "
                       "off."))
    guest_row = Adw.SwitchRow(title=tr("Guest mode"))
    g.add(guest_row)
    page.add(g)

    def show_guest():
        state["busy"] = True
        guest_row.set_active(guest.active())
        guest_row.set_subtitle(guest_subtitle(guest.active(), guest.since()))
        state["busy"] = False

    def on_guest(row, _p):
        if state["busy"]:
            return
        if not guest.set_active(row.get_active()):
            toast(page, tr("Guest mode could not be changed"))
        show_guest()
    guest_row.connect("notify::active", on_guest)

    # --- what leaves the computer
    out = Adw.PreferencesGroup(
        title=tr("What Leaves This Computer"),
        description=tr("Everything the system and ZETA send on the internet by themselves, and when. "
                       "The conversation, memories, your voice and your files never leave. Programs "
                       "you open yourself, such as the browser, connect on their own terms."))
    page.add(out)
    zeta_group = Adw.PreferencesGroup(title="ZETA")
    system_group = Adw.PreferencesGroup(title=tr("System"))
    page.add(zeta_group)
    page.add(system_group)

    def save_setting(key, value):
        if key == SWITCH_MAP:
            from monitor import geo
            geo.set_enabled(value)
            return
        if key == SWITCH_GREETING_WEATHER:
            from core import greeting
            greeting.save_setting("weather", value)
            return
        if key == SWITCH_ANTIVIRUS:
            # an administrator's password; closed or refused: the row shows the real state again
            run_quiet(["pkexec", ANTIVIRUS_HELPER, "on" if value else "off"], timeout=120)
            return
        from intelligence.registry import load_settings, save_settings
        st = load_settings()
        st[key] = value
        if key == SWITCH_WEB and value:
            st.pop("web_lookup_declined", None)
        save_settings(st)

    def on_switch(row, _p, key):
        if state["busy"]:
            return

        value = row.get_active()            # read here: GTK is not touched from the thread

        def work():
            save_setting(key, value)
            return gather()
        bg(work, show_out)

    def open_page(_b, key):
        root = page.get_root()
        if hasattr(root, "show"):
            root.show(key)

    def show_out(facts):
        if isinstance(facts, Exception):
            toast(page, tr("Choice not saved: {error}").format(error=facts))
            return
        state["busy"] = True
        for group, key, section in zip((zeta_group, system_group), ("zeta", "system"), model(facts)):
            clear(group, key)
            for item in section.items:
                if item.switch:
                    row = Adw.SwitchRow(title=item.title, subtitle=subtitle(item))
                    row.set_active(item.state == ON)
                    row.set_sensitive(item.sensitive)
                    row.connect("notify::active", on_switch, item.switch)
                else:
                    row = Adw.ActionRow(title=item.title, subtitle=subtitle(item))
                    if item.link:
                        b = Gtk.Button(label=tr("Open"), valign=Gtk.Align.CENTER)
                        b.connect("clicked", open_page, item.link)
                        row.add_suffix(b)
                add(group, key, row)
        state["busy"] = False

    def refresh(*_a):
        read_use()
        show_guest()
        bg(gather, show_out)

    # shown again (a click on the bar's sign while Settings is open): read again
    page.connect("map", refresh)
    return page
