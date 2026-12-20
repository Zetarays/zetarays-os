# SPDX-License-Identifier: GPL-3.0-or-later
"""Understand the request locally: sentence -> [(capability, arguments)].

Fast (milliseconds), offline, deterministic. It recognizes the verb, then the
object; names (apps, folders, files) are checked against the real system in
the capabilities. Compound sentences («open firefox and close the terminal»)
become several actions in sequence. If it does not understand, it returns
None: the model is then asked to choose among the same capabilities.
"""
from __future__ import annotations

import os
import re
import shutil

from i18n_data import load

from . import state as S

# Both Italian and English are understood, whatever the system language. The
# patterns that hold Italian words (what the user says or types) are language
# data: they live in i18n-data/understanding.json, keyed by the capability they
# recognize (or by the name of the constant they define). Pure English
# patterns stay here in the code.
_W = load("understanding")

# polite words at the beginning and at the end: they are stripped
_PREAMBLE = re.compile(_W["preamble"])
# (the final word must be a word on its own: «open snow» does not lose «now»)
_TRAILING = re.compile(_W["trailing"])

# verbs (after norm: lowercase, no accents)
V_OPEN = _W["v_open"]
V_CLOSE = _W["v_close"]
V_RESTART = _W["v_restart"]
V_SWITCH = _W["v_switch"]
V_CREATE = _W["v_create"]
V_SEARCH = _W["v_search"]
V_DELETE = _W["v_delete"]
V_TURN_ON = _W["v_turn_on"]
V_TURN_OFF = _W["v_turn_off"]

_COMPUTER = _W["computer"]

# places (well-known folders), in Italian and in English
_PLACES = _W["places"]
_PLACE_PREP = _W["place_prep"]


def _clean(text):
    t = S.norm(text)
    t = t.replace("’", "'")
    t = _PREAMBLE.sub("", t)
    t = _TRAILING.sub("", t)
    return t.strip()


def _number(t):
    m = re.search(_W["number"], t)
    return int(m.group(1)) if m else None


def _place(t):
    """«on the desktop», «in my documents folder», «in downloads» (and the
    Italian prepositions and folder names) -> name of the place."""
    m = re.search(r"\b" + _PLACE_PREP + _W["place"] + _PLACES + r")\b", t)
    return m.group(1) if m else None


def _strip_place(t):
    return re.sub(r"\s+" + _PLACE_PREP + _W["strip_place"] + _PLACES +
                  r")(?:\s+folder)?\b", "", t).strip()


# A name containing a connective («and then», «then», «and open…», or their
# Italian equivalents) is not a name: it is the rest of a compound sentence
# that was not understood. The request «create a folder trips and then open
# it», said in Italian, created a folder named «trips and then open it»
# (actually seen). Better not to understand at all.
_CONNECTIVE = re.compile(_W["connective"])


def _valid_name(n):
    return bool(n) and not _CONNECTIVE.search(n)


def _object_name(t):
    """strips «the file», «the folder», articles and quotes (in both languages)"""
    t = re.sub(_W["object_name"], "", t.strip())
    t = re.sub(r"^(?:the |a |an |my |this )?(?:(?:file|folder|document|image|photo|picture) )?"
               r"(?:(?:called|named) )?", "", t)
    return t.strip().strip("«»\"'“”")


def _system(t):
    """Power: only if the computer is named (or the verb stands alone)."""
    if re.fullmatch(_W["restart_system.1"] + _COMPUTER + r")?", t) or \
            re.fullmatch(_W["restart_system.2"] + _COMPUTER, t):
        return "restart_system", {}
    if re.fullmatch(_W["shutdown_system"] + _COMPUTER + r")?", t) or \
            re.fullmatch(r"(?:turn off|switch off|shut down|power down) " + _COMPUTER, t) or \
            re.fullmatch(r"(?:turn|switch|shut) " + _COMPUTER + r" (?:off|down)", t):
        return "shutdown_system", {}
    if re.fullmatch(_W["suspend_system"] + _COMPUTER + r")?", t) or \
            re.fullmatch(r"put " + _COMPUTER + r" to sleep|put " + _COMPUTER + r" in standby", t):
        return "suspend_system", {}
    if re.fullmatch(_W["lock_screen.1"] + _COMPUTER + _W["lock_screen.2"], t):
        return "lock_screen", {}
    if re.fullmatch(_W["logout"], t):
        return "logout", {}
    return None


def _network(t):
    wifi = _W["wifi"]
    if re.fullmatch(V_TURN_ON + " " + wifi, t) or re.fullmatch(r"(?:turn|switch) " + wifi + r" on", t):
        return "wifi_on", {}
    if re.fullmatch(V_TURN_OFF + " " + wifi, t) or re.fullmatch(r"(?:turn|switch) " + wifi + r" off", t):
        return "wifi_off", {}
    if re.fullmatch(_W["wifi_disconnect"], t) or \
            re.fullmatch(r"disconnect(?: me)?(?: from)?(?: the)? (?:wi[ -]?fi|(?:wi[ -]?fi )?network|internet)", t):
        return "wifi_disconnect", {}
    # Bluetooth devices: «connect the headphones» is not a network
    devices = _W["devices"]
    m = re.fullmatch(_W["wifi_connect"], t) or \
        re.fullmatch(r"(?:connect|join)(?: me)?(?: to)?(?: the)? (?:(?:wi[ -]?fi )?network |wi[ -]?fi )?"
                     r"(.+?)(?: (?:with|using)(?: the)? password (.+))?", t)
    if m and not re.match(devices, m.group(1)) and \
            not re.search(r"\b(?:headphones|earbuds|headset|mouse|keyboard|speakers?)$", m.group(1)):
        return "wifi_connect", {"network": m.group(1).strip("«»\"'“” "), "password": m.group(2)}
    if re.search(_W["wifi_list"], t) or \
            re.search(r"\b(?:available|nearby) (?:wi[ -]?fi )?networks\b|\b(?:which|what) (?:wi[ -]?fi )?networks\b|"
                      r"\b(?:networks|wi[ -]?fi networks?) (?:available|nearby|around)\b|"
                      r"\b(?:list|show)(?: me)?(?: the)? (?:wi[ -]?fi )?networks\b", t):
        return "wifi_list", {}
    if re.search(_W["network_status"], t) or \
            re.search(r"\b(?:network status|am i (?:connected|online)|is (?:the )?internet working|"
                      r"do i have internet|ip address|my ip\b|which network|what network|current network)", t):
        return "network_status", {}
    bt = _W["bt"]
    if re.fullmatch(V_TURN_ON + " " + bt, t) or re.fullmatch(r"(?:turn|switch) " + bt + r" on", t):
        return "bluetooth_on", {}
    if re.fullmatch(V_TURN_OFF + " " + bt, t) or re.fullmatch(r"(?:turn|switch) " + bt + r" off", t):
        return "bluetooth_off", {}
    if re.search(_W["bluetooth_devices"], t) or \
            re.search(r"bluetooth devices|bluetooth (?:connected|nearby|paired)|paired devices", t):
        return "bluetooth_devices", {}
    bt_types = _W["bt_types"]
    m = re.fullmatch(_W["bluetooth_connect.1"], t)
    if m and re.search(bt_types, t):
        return "bluetooth_connect", {"device": re.sub(_W["bluetooth_connect.2"], "", m.group(1))
                                     if len(m.group(1).split()) > 1 else m.group(1)}
    m = re.fullmatch(r"(?:connect|pair)(?: my| the)? (.+?)(?: (?:via|over|with|using) bluetooth)?", t)
    if m and re.search(bt_types, t):
        name = m.group(1)
        if len(name.split()) > 1:      # «sony headphones» -> «sony»
            name = re.sub(r"^(?:headphones|earbuds|headset|mouse|keyboard|speakers?) | "
                          r"(?:headphones|earbuds|headset|mouse|keyboard|speakers?)$", "", name)
        return "bluetooth_connect", {"device": name}
    m = re.fullmatch(_W["bluetooth_disconnect"], t) or \
        re.fullmatch(r"(?:disconnect|unpair)(?: my| the)? (.+?)(?: bluetooth)?", t)
    if m and re.search(bt_types, t):
        return "bluetooth_disconnect", {"device": m.group(1)}
    return None


def _adjustments(t):
    if re.search(_W["adjustments"], t):
        return None                    # «sound settings» is a page, not the volume
    n = _number(t)
    # «make the music a bit louder», «quieter», «make it louder»: the volume, in words
    if not re.search(_W["set_volume.1"], t):
        if re.search(_W["set_volume.2"], t) or \
                re.search(r"\b(?:louder|turn (?:it|the music|the sound|the audio) up|"
                          r"turn up the (?:music|sound|audio))\b", t):
            return "set_volume", {"change": 10}
        if re.search(_W["set_volume.3"], t) or \
                re.search(r"\b(?:quieter|softer|turn (?:it|the music|the sound|the audio) down|"
                          r"turn down the (?:music|sound|audio))\b", t):
            return "set_volume", {"change": -10}
    # questions about slowness: «is something slowing down the computer?»,
    # «why is it so slow?», «why is my computer so slow?»
    if (re.search(_W["list_processes.1"], t) or
            re.search(r"\bslow(?:ing|s)? (?:down|it down|me down)\b|\bslowing\b|"
                      r"\b(?:is|so|very|too|running|really|being|got) (?:so |very |too |really )?slow\b|"
                      r"\b(?:frozen|sluggish|laggy|lagging)\b", t)) and \
            not re.search(_W["list_processes.2"], t):
        return "list_processes", {"by": "cpu"}
    if re.search(_W["set_volume.4"], t):
        if re.search(_W["set_volume.5"], t) or t in _W["set_volume.6"]:
            return "set_volume", {"mute": True}
        if re.search(_W["set_volume.7"], t):
            return "set_volume", {"mute": False}
        if n is not None and re.search(_W["set_volume.8"], t):
            return "set_volume", {"level": n}          # «raise the volume to 60%»: 60, not +60
        if re.search(_W["set_volume.9"], t):
            return "set_volume", {"change": n if n is not None else 10}
        if re.search(_W["set_volume.10"], t):
            return "set_volume", {"change": -(n if n is not None else 10)}
        if n is not None:
            return "set_volume", {"level": n}
        return "set_volume", {}
    if t in _W["set_volume.11"]:
        return "set_volume", {"mute": True}
    if t in ("unmute",):
        return "set_volume", {"mute": False}
    if re.search(_W["set_brightness.1"], t):
        if n is not None and re.search(_W["set_brightness.2"], t):
            return "set_brightness", {"level": n}
        if re.search(_W["set_brightness.3"], t):
            return "set_brightness", {"change": n if n is not None else 10}
        if re.search(_W["set_brightness.4"], t):
            return "set_brightness", {"change": -(n if n is not None else 10)}
        return "set_brightness", ({"level": n} if n is not None else {})
    m = re.search(_W["set_theme"], t)
    if m:
        return "set_theme", {"theme": m.group(1) or m.group(2)}
    m = re.search(r"\b(light|dark) (?:theme|mode)\b|\b(?:theme|mode) (?:to )?(light|dark)\b", t)
    if m:
        return "set_theme", {"theme": m.group(1) or m.group(2)}
    m = re.fullmatch(_W["set_wallpaper.1"], t) or \
        re.fullmatch(r"(?:change|set|switch)(?: the| my)? (?:wallpaper|background|desktop background)"
                     r"(?: to| with)? (.+)", t) or \
        re.fullmatch(r"(?:use|set|make) (.+?) as (?:the |my )?(?:wallpaper|background|desktop background)", t) or \
        re.fullmatch(r"(?:use|set|put|choose|apply)(?: the| a)? (.+?) (?:wallpaper|background)", t) or \
        re.fullmatch(_W["set_wallpaper.2"], t)
    if m:
        return "set_wallpaper", {"image": _object_name(m.group(1))}
    if re.search(_W["screenshot"], t):
        return "screenshot", {}
    m = re.fullmatch(_W["current_time_place"], t.rstrip(" ?"))
    if m:
        return "current_time", {"place": m.group(1).strip()}
    if re.search(_W["current_time"], t) or \
            re.search(r"\bwhat time is it\b|\bwhat(?:'s| is) the (?:time|date)\b|\bwhat day is (?:it|today)\b|"
                      r"\bwhat(?:'s| is) today(?:'s date)?\b|\bwhat date is it\b|(?<!\ball )\bthe time\b$", t):
        from . import cap_compute         # «what's the date 45 days from today»: a date to work out
        return cap_compute.understand(t) or ("current_time", {})
    if is_definition_question(t):
        # «what is a CPU?»: knowledge, for the model, not a reading of the
        # current usage (seen in 2.1: «CPU at 0%»)
        return None
    if re.search(_W["system_status.1"], t) or \
            re.search(r"\bhow much (?:ram|memory)\b|\b(?:ram|memory) usage\b|\bfree (?:ram|memory)\b", t):
        return "system_status", {"what": "ram"}
    if re.search(_W["system_status.2"], t) or \
            re.search(r"\b(?:free (?:disk )?space|disk space|how much space|disk (?:is )?full|disk usage|"
                      r"storage space)\b", t):
        return "system_status", {"what": "disk"}
    if re.search(_W["system_status.3"], t):
        return "system_status", {"what": "battery"}
    if re.search(_W["system_status.4"], t) and \
            not re.search(r"\bprocess", t):
        return "system_status", {"what": "cpu"}
    if re.search(_W["system_status.5"], t) or \
            re.search(r"\b(?:system|computer) status\b|\bhow is (?:the|my) (?:computer|system)(?: doing)?\b|"
                      r"\bstatus of the (?:system|computer)\b", t):
        return "system_status", {}
    if re.search(_W["list_processes.3"], t) or \
            re.search(r"\bwho(?:'s| is) (?:using|eating|hogging)\b|\bwhat(?:'s| is) (?:using|eating|hogging)\b|"
                      r"\bwhich (?:apps|programs) (?:are )?using\b", t):
        return "list_processes", {"by": "memory" if re.search(_W["list_processes.4"], t) else "cpu"}
    return None


_DEST = (_W["dest"])


_URL = r"((?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}(?:[/?#]\S*)?)"


# words that are never (part of) the name before «folder»: «create a new
# folder» has no name, «make a zip of the folder» is not a folder to create
_NOT_FOLDER_NAMES = {"new", "empty", "blank", "another", "one", "some", "of", "the", "a", "an", "my", "this",
                     "that", "in", "on", "to", "from", "with", "for", "and", "or", "into", "inside"}


def _folder_name(text):
    """The name of a folder to create: «per il viaggio» in Italian (and
    «for the trip») is the folder «viaggio» («trip»), not «per il viaggio»."""
    return re.sub(_W["folder_purpose"], "", _object_name(_strip_place(text))).strip()


def _file(t):
    if re.search(_W["not_a_file"], t):
        return None        # «transfer 50 euros to Marco», «find me a restaurant nearby»
    place = _place(t)
    # «open the website www.debian.org», «go to wikipedia.org», «open https://…»
    m = re.fullmatch(r"(?:" + V_OPEN + _W["open_url.1"] + _URL, t)
    if m:
        return "open_url", {"url": m.group(1)}
    # after a plain «open», «notes.txt» is a file: it is a website only if the user says so
    m = re.fullmatch(V_OPEN + r"\s+" + _URL, t)
    if m and re.match(r"(?:https?://|www\.)|.*\.(?:com|org|net|it|eu|io|dev|info|gov|edu|co|uk|de|fr|es|ch|"
                      r"app|ai|me|tv|news|blog|wiki)(?:[/?#]|$)", m.group(1)):
        return "open_url", {"url": m.group(1)}
    m = re.fullmatch(V_OPEN + _W["open_url.2"], t)
    if m:
        return "open_url", {"url": m.group(1)}
    # programs: where they are, which command starts them, which package
    m = re.fullmatch(_W["where_is_program.1"], t) or \
        re.fullmatch(r"(?:which|what) command (?:launches|starts|opens|runs)\s+(.+)", t) or \
        re.fullmatch(_W["where_is_program.2"], t) or \
        re.fullmatch(r"(?:which|what) package (?:provides|contains|installs|has|owns)\s+(.+)", t) or \
        re.fullmatch(_W["where_is_program.3"], t) or \
        re.fullmatch(r"(?:where is|where's|show me|show|what is|what's)\s+(?:the )?"
                     r"(?:executable|binary|program file|desktop file|\.desktop file|desktop entry|launcher|"
                     r"launch command)\s+(?:of|for)\s+(.+)", t) or \
        re.fullmatch(r"(?:where is|where's|where are)\s+(.+?)\s+installed", t) or \
        re.fullmatch(_W["where_is_program.4"], t) or \
        re.fullmatch(_W["where_is_program.5"], t)
    if m:
        return "where_is_program", {"app": _object_name(m.group(1))}
    if re.fullmatch(_W["list_appimages"], t) or \
            re.fullmatch(r"(?:find|show|list|search for)\s+(?:me )?(?:my |the |all |all my )?appimages?", t):
        return "list_appimages", {}
    # "where is firefox" / "where's nmap": a program, not a file
    m = re.fullmatch(_W["where_is_program.6"], t)
    if m and _is_program(m.group(1)):
        return "where_is_program", {"app": _object_name(m.group(1))}
    # «can you show me the photos I downloaded», «let me see the documents»,
    # «show me my photos», «let me see the downloads»
    m = re.match(_W["open_folder.1"], t)
    if m:
        rest = m.group(1)
        if re.search(_W["open_folder.2"], rest):
            return "open_folder", {"folder": "downloads"}
        for word, folder in _W["folder_words"]:
            if re.search(r"\b%s\b" % word, rest):
                return "open_folder", {"folder": folder}
    m = re.fullmatch(V_CREATE + _W["create_folder"], t)
    if m and _valid_name(_folder_name(m.group(1))):
        return "create_folder", {"name": _folder_name(m.group(1)), "location": place or "home"}
    # «create a travel folder on the desktop»: in English the name may come
    # before the word «folder»
    m = re.fullmatch(V_CREATE + r" (?:a |an |the |my )?(?:new )?((?:[\w'.-]+ ){0,2}[\w'.-]+) (?:folder|directory)",
                     _strip_place(t))
    if m and _valid_name(m.group(1)) and not set(m.group(1).split()) & _NOT_FOLDER_NAMES:
        return "create_folder", {"name": m.group(1), "location": place or "home"}
    m = re.fullmatch(V_CREATE + _W["create_file"], t) or \
        re.fullmatch(V_CREATE + r" (?:a |the )?(?:new )?(?:text )?file(?: called| named)? (.+?)"
                     r"(?: (?:with the text|with text|containing|that says|saying) (.+))?", t)
    if m and _valid_name(_object_name(_strip_place(m.group(1)))):
        return "create_file", {"name": _object_name(_strip_place(m.group(1))), "location": place or "documents",
                               "text": m.group(2) or ""}
    m = re.fullmatch(_W["rename_item"], t) or \
        re.fullmatch(r"(?:rename|change the name of)\s+(.+?)\s+(?:to|as|into)\s+(.+)", t)
    if m and _valid_name(m.group(2)):
        return "rename_item", {"item": _object_name(_strip_place(m.group(1))),
                               "new_name": _object_name(m.group(2)), "location": place}
    m = re.fullmatch(_W["copy_item"] + _DEST + r"(.+)", t)
    if m and _valid_name(m.group(2)):
        return "copy_item", {"item": _object_name(m.group(1)), "destination": m.group(2)}
    m = re.fullmatch(_W["move_item.1"] + _DEST + r"(.+)", t)
    if m and not re.search(_W["move_item.2"], m.group(2)) and _valid_name(m.group(2)) and \
            not re.search(r"\bdock\b|full ?screen", m.group(2)):
        return "move_item", {"item": _object_name(m.group(1)), "destination": m.group(2)}
    m = re.fullmatch(V_DELETE + _W["delete_item.1"], t) or \
        re.fullmatch(_W["delete_item.2"], t) or \
        re.fullmatch(r"(?:move|put|throw|send)\s+(.+?)\s+(?:in|into|to)(?: the)? (?:trash|recycle bin)(?: can)?", t)
    if m:
        location = m.group(2) if m.lastindex and m.lastindex >= 2 else None
        return "delete_item", {"item": _object_name(_strip_place(m.group(1))), "location": location or place}
    m = re.fullmatch(_W["show_location"], t) or \
        re.fullmatch(r"(?:where is|where's|wheres|show (?:me )?the location of|"
                     r"open the (?:containing )?folder (?:of|containing|that contains|for)|"
                     r"which folder (?:is|contains))\s+(.+?)(?:\s+in)?", t) or \
        re.fullmatch(r"(?:show me|tell me) where\s+(.+?)\s+(?:is|are)", t)
    if m and re.search(_W["file_like"], m.group(1)):
        # «where is vacation.jpg», «where is my CV»; «where is Mecca» is geography
        return "show_location", {"item": _object_name(m.group(1))}
    m = re.fullmatch(V_SEARCH + _W["search_files"], t)
    if m and m.group(1) not in ("", "file", "files") and (
            not re.match(r"(?:dove|dov'|where)\b", t) or re.search(_W["file_like"], m.group(1))):
        return "search_files", {"text": _object_name(_strip_place(m.group(1))), "location": place}
    m = re.fullmatch(_W["download_file"], t)
    if m:
        return "download_file", {"url": m.group(1), "location": place or "downloads"}
    return None


def _apps_and_windows(t):
    if re.fullmatch(_W["close_all_windows"], t) or \
            re.fullmatch(r"close(?: all(?: the| my)? (?:windows|apps|applications|programs)| everything)", t):
        return "close_all_windows", {}
    if re.fullmatch(_W["close_window"], t) or \
            re.fullmatch(r"close(?: this| the| the current| the active)? window", t):
        return "close_window", {}
    m = re.fullmatch(_W["force_close_application"], t) or \
        re.fullmatch(r"(?:force[ -]quit|force[ -]close|kill)\s+(.+)", t)
    if m:
        return "force_close_application", {"app": m.group(1)}
    m = re.fullmatch(_W["minimize_window.1"], t) or \
        re.fullmatch(_W["minimize_window.2"], t)
    if m:
        return "minimize_window", {"app": m.group(1) or ""}
    m = re.fullmatch(_W["maximize_window"], t) or \
        re.fullmatch(r"(?:maximi[sz]e|enlarge)(?: the window(?: of)?)?(?: (.+))?", t)
    if m:
        return "maximize_window", {"app": m.group(1) or ""}
    m = re.fullmatch(_W["fullscreen_window"], t) or \
        re.fullmatch(r"(?:go |make it |toggle )?full ?screen(?: (?:for|on) (.+))?|"
                     r"(?:make|put|set|switch) (.+?) (?:to |in |into )?full ?screen", t)
    if m:
        return "fullscreen_window", {"app": m.group(1) or m.group(2) or ""}
    roles = (_W["roles"])
    roles_en = (r"(web browser|browser|email client|mail client|email|mail|file manager|files|terminal|"
                r"text editor|editor|video player|media player|music player|pdf viewer|pdf reader|pdf|"
                r"image viewer|photo viewer|images)")
    m = re.fullmatch(_W["set_default_app.1"] + roles +
                     _W["set_default_app.2"], t) or \
        re.fullmatch(r"(?:set|use|make|choose)\s+(.+?)\s+(?:as\s+)?(?:the |my )?(?:default |system )" + roles_en, t) or \
        re.fullmatch(r"(?:set|use|make|choose)\s+(.+?)\s+as\s+(?:the |my )?" + roles_en +
                     r"(?: by default)?", t)
    if m:
        return "set_default_app", {"app": m.group(1), "role": m.group(2)}
    m = re.fullmatch(_W["set_default_app.3"] + roles +
                     _W["set_default_app.4"], t) or \
        re.fullmatch(r"(?:set|change|switch)\s+(?:the |my )?default\s+" + roles_en + r"\s+(?:to|as)\s+(.+)", t)
    if m:
        return "set_default_app", {"role": m.group(1), "app": m.group(2)}
    if (re.search(_W["list_default_apps.1"], t) or
            re.search(r"\bdefault (?:apps|applications|programs)\b|"
                      r"\bwhat(?:'s| is) (?:the |my )?default (?:browser|terminal|file manager|email|mail)\b|"
                      r"\bwhich (?:browser|terminal|file manager) is (?:the )?default\b", t)) and \
            not re.search(_W["list_default_apps.2"], t):
        return "list_default_apps", {}
    m = re.fullmatch(V_SWITCH + r"\s+(.+)", t)
    if m and S.find_app(m.group(1)):
        return "focus_application", {"app": m.group(1)}
    if re.search(_W["list_running_applications"], t) or \
            re.search(r"\b(?:what|which) (?:apps|applications|programs|windows) (?:are |do i have |i have )?(?:open|running)\b|"
                      r"\b(?:apps|applications|programs|windows) (?:are )?(?:open|running)\b|"
                      r"\b(?:list|show)(?: me)?(?: the| all)? (?:open|running) (?:apps|applications|programs|windows)\b|"
                      r"^running (?:apps|applications|programs)$", t):
        return "list_running_applications", {}
    if re.search(_W["list_installed_applications"], t) or \
            re.search(r"\b(?:what|which) (?:apps|applications|programs) (?:are |do i have |i have )?installed\b|"
                      r"\b(?:list|show)(?: me)?(?: the| all)? installed (?:apps|applications|programs)\b|"
                      r"^installed (?:apps|applications|programs)$", t):
        return "list_installed_applications", {}
    m = re.fullmatch(_W["is_installed.1"], t)
    if m and re.search(_W["is_installed.2"], t):
        return "is_installed", {"app": m.group(1)}
    m = re.fullmatch(r"(?:is|do i have|have i got|have i) (.+?) installed\??", t)
    if m:
        return "is_installed", {"app": m.group(1)}
    m = re.fullmatch(_W["install_package"], t) or \
        re.fullmatch(r"install\s+(?:the )?(?:program |package |app )?(.+)", t)
    if m:
        return "install_package", {"package": m.group(1)}
    m = re.fullmatch(_W["remove_package"], t)
    if m:
        return "remove_package", {"package": m.group(1)}
    m = re.fullmatch(_W["dock_add"], t) or \
        re.fullmatch(r"(?:add|put|pin)\s+(.+?)\s+(?:to|on|in)(?: the)? dock", t)
    if m:
        return "dock_add", {"app": m.group(1)}
    m = re.fullmatch(_W["dock_remove"], t) or \
        re.fullmatch(r"(?:remove|take|unpin)\s+(.+?)\s+(?:from|off)(?: the)? dock", t)
    if m:
        return "dock_remove", {"app": m.group(1)}
    # settings (also «wifi settings», «open the sound settings»,
    # «open sound settings»)
    m = re.fullmatch(r"(?:" + V_OPEN + _W["open_settings"], t) or \
        re.fullmatch(r"(?:" + V_OPEN + r"\s+)?(?:the |my )?(?:system )?(?:settings|preferences)"
                     r"(?:\s+(?:for |of |on |about )?(?:the )?(.+))?", t) or \
        re.fullmatch(r"(?:" + V_OPEN + r"\s+)?(?:the |my )?(.+?)\s+(?:settings|preferences)", t)
    if m:
        return "open_settings", {"page": m.group(1) or ""}
    # restart an app (the computer is handled by _system, which runs first)
    m = re.fullmatch(V_RESTART + r"\s+(.+)", t)
    if m:
        return "restart_application", {"app": m.group(1)}
    m = re.fullmatch(V_CLOSE + r"\s+(.+)", t)
    if m:
        return "close_application", {"app": m.group(1)}
    m = re.fullmatch(V_OPEN + r"\s+(.+)", t)
    if m:
        obj = m.group(1).strip()
        if re.match(r"https?://|www\.", obj):
            return "open_url", {"url": obj}
        cleaned = re.sub(_W["open_folder.4"], "", obj)
        folder_en = re.match(r"(?:the |my )?(?:folder |directory )|(?:the |my )?.+ folder$", obj)
        if folder_en:               # «open the documents folder», «open the folder projects»
            cleaned = re.sub(r"^(?:the |my )?(?:folder |directory )?(?:called |named )?|\s+folder$", "", obj)
        elif re.match(r"(?:the |my )", obj):
            cleaned = re.sub(r"^(?:the |my )", "", obj)
        if S.norm(cleaned) in _W["open_folder.5"] or _place("in " + cleaned) == cleaned or \
                re.match(_W["open_folder.6"], obj) or folder_en:
            return "open_folder", {"folder": cleaned}
        if re.search(r"\.[a-z0-9]{2,5}$", obj) or re.match(_W["open_file"], obj) or \
                re.match(r"(?:the |my |a )?(?:file|document|image|photo|picture) ", obj):
            return "open_file", {"item": _object_name(_strip_place(obj)), "location": _place(t)}
        return "open_application", {"app": obj}
    return None


def _desktop(t):
    """The Trash, the workspaces, the music and the night light (4.5)."""
    if re.search(_W["empty_trash"], t):
        return "empty_trash", {}
    m = re.search(_W["go_to_workspace"], t)
    if m:
        return "go_to_workspace", {"number": int(m.group(1))}
    for action in ("pause", "play", "toggle", "next", "previous"):
        if re.search(_W["media." + action], t):
            return "media_control", {"action": "play_pause" if action == "toggle" else action}
    if re.search(_W["night_light.on"], t):
        return "night_light", {"on": True}
    if re.search(_W["night_light.off"], t):
        return "night_light", {"on": False}
    if re.search(_W["night_light"], t):
        return "night_light", {}
    # «kill the program that is using all the CPU»: first the list of what
    # uses it (a process is never ended from a guess about which one)
    if re.search(_W["busy_process"], t):
        return "list_processes", {"by": "memory" if re.search(_W["busy_memory"], t) else "cpu"}
    return None


_RULES = (_desktop, _system, _network, _adjustments, _file, _apps_and_windows)


def _documents(t):
    """Searching inside files, and «open the second one» on the list just
    shown (intelligence/documents.py; language data: documents.json)."""
    from .. import documents
    return documents.understand(t)


# first: «find the file where it says …» is otherwise a search by name
_RULES = (_documents,) + _RULES


def _knowledge(t):
    """The weather, the headlines, a web page to read, the user's town
    (agent/cap_knowledge.py; language data: weather.json, news.json,
    websearch.json)."""
    from . import cap_knowledge
    return cap_knowledge.understand(t)


# before the 4.5 rules: «use milan for the weather» is otherwise an app to open
_RULES = _RULES[:_RULES.index(_desktop)] + (_knowledge,) + _RULES[_RULES.index(_desktop):]


def _undo(t):
    """«undo», «undo that», «what did you do today?» (agent/cap_undo.py;
    language data: undo.json)."""
    from . import cap_undo
    return cap_undo.understand(t)


# first: «go back» (and its Italian twin) is otherwise an app to switch back to
_RULES = (_undo,) + _RULES


def _settings(t):
    """Settings by voice (agent/cap_settings.py) and a web search in the
    browser (agent/cap_system.py); language data: settings.json."""
    from . import cap_settings, cap_system
    return cap_settings.understand(t) or cap_system.understand_first(t)


def _old_recognizer(t):
    """What only the old recognizer understood (agent/cap_system.py): last,
    where the old recognizer used to run."""
    from . import cap_system
    return cap_system.understand_last(t)


# before the 4.5 rules: «move the bar to the top» is otherwise a file to move
# and «search google for cats» a file to find; before the weather too, which
# takes «night light from sunset to sunrise» for a question about the sun
_RULES = _RULES[:_RULES.index(_knowledge)] + (_settings,) + _RULES[_RULES.index(_knowledge):] + (_old_recognizer,)


def _privacy(t):
    """ZETA's guest mode on, «end it», «is it on?» (agent/cap_privacy.py;
    language data: privacy.json)."""
    from . import cap_privacy
    return cap_privacy.understand(t)


# first: «turn on guest mode» is otherwise a setting to turn on
_RULES = (_privacy,) + _RULES


def _repair(t):
    """«why is the computer slow?», «restart the audio», «do the first one»
    (agent/cap_repair.py; language data: repair.json)."""
    from . import cap_repair
    return cap_repair.understand(t)


# right after undo: «the computer is slow» is otherwise the list of processes,
# «restart the audio» the volume and «restart the network» an app to restart
_RULES = _RULES[:_RULES.index(_undo) + 1] + (_repair,) + _RULES[_RULES.index(_undo) + 1:]


def _phone(t):
    """«send this file to the phone», «where is my phone?», its battery and
    notifications (agent/cap_phone.py; language data: phone.json)."""
    from . import cap_phone
    return cap_phone.understand(t)


# right after guest mode: «where is my phone?» is otherwise a file to find
# and «send it to the phone» a file to move
_RULES = _RULES[:_RULES.index(_privacy) + 1] + (_phone,) + _RULES[_RULES.index(_privacy) + 1:]


def _captions(t):
    """«turn on the captions», «captions translated into Italian», «turn off
    the captions» (agent/cap_captions.py; language data: captions.json)."""
    from . import cap_captions
    return cap_captions.understand(t)


# right after guest mode: «show me the captions» is otherwise an app to open
_RULES = _RULES[:_RULES.index(_privacy) + 1] + (_captions,) + _RULES[_RULES.index(_privacy) + 1:]


def _winapps(t):
    """«install this Windows program», «open setup.exe», «install wine»,
    «remove the Windows program X», Steam and Windows games
    (agent/cap_winapps.py; language data: winapps.json)."""
    from . import cap_winapps
    return cap_winapps.understand(t)


# before the documents: «open setup.exe» is otherwise a file to open and
# «install wine» / «uninstall notepad» a package to install or remove
_RULES = _RULES[:_RULES.index(_documents)] + (_winapps,) + _RULES[_RULES.index(_documents):]


def _tidy(t):
    """«tidy up Downloads», «find the duplicates», «move the old photos to
    Pictures», and «yes» / «no» to the plan just shown
    (agent/cap_tidy.py; language data: tidy.json)."""
    from . import cap_tidy
    return cap_tidy.understand(t)


# right before undo: a bare «cancel» answers the plan just shown, and «move
# the old photos to Pictures» is otherwise a file to move
_RULES = _RULES[:_RULES.index(_undo)] + (_tidy,) + _RULES[_RULES.index(_undo):]


def _safety(t):
    """«create a restore point», «go back to yesterday» (opens the choice,
    never restores), «limit the charge to 80%» (agent/cap_safety.py;
    language data: safety.json)."""
    from . import cap_safety
    return cap_safety.understand(t)


# right after guest mode: «limit the charge to 80%» is otherwise a level to set
_RULES = _RULES[:_RULES.index(_privacy) + 1] + (_safety,) + _RULES[_RULES.index(_privacy) + 1:]


def _family(t):
    """«how long did I use the computer today?», «how much time does Luca
    have left?» (agent/cap_family.py; language data: family.json). Read only."""
    from . import cap_family
    return cap_family.understand(t)


# right after guest mode: «how long did I use firefox» is otherwise an app to
# open, and «how much time do I have left» the battery
_RULES = _RULES[:_RULES.index(_privacy) + 1] + (_family,) + _RULES[_RULES.index(_privacy) + 1:]


def _devices(t):
    """«show the on-screen keyboard», «turn on the hotspot», «game mode»
    (agent/cap_devices.py; language data: devices.json)."""
    from . import cap_devices
    return cap_devices.understand(t)


# right after guest mode: «turn on the hotspot» and «turn on game mode» are
# otherwise settings to turn on, «open the on-screen keyboard» an app to open
_RULES = _RULES[:_RULES.index(_privacy) + 1] + (_devices,) + _RULES[_RULES.index(_privacy) + 1:]


def _netguard(t):
    """«am I safe?», «who is on my network?», «block 203.0.113.7», «which
    ports are open?» (agent/cap_netguard.py; language data: netguard.json)."""
    from . import cap_netguard
    return cap_netguard.understand(t)


# right after the devices: «scan the network» or «check the security» are
# otherwise searches or settings
_RULES = _RULES[:_RULES.index(_devices) + 1] + (_netguard,) + _RULES[_RULES.index(_devices) + 1:]


def _snap_record_recent(t):
    """«put firefox on the left and the terminal on the right», «start a
    screen recording», «open my latest download» (agent/cap_snap.py,
    cap_record.py, cap_recent.py; language data: snap.json, record.json,
    recent.json)."""
    from . import cap_recent, cap_record, cap_snap
    return cap_snap.understand(t) or cap_record.understand(t) or cap_recent.understand(t)


# before the 4.5 rules: «put firefox on the left» is otherwise a file to move,
# «start a screen recording» and «open my latest download» apps to open
_RULES = _RULES[:_RULES.index(_desktop)] + (_snap_record_recent,) + _RULES[_RULES.index(_desktop):]


def _actions_501(t):
    """5.1: «how much is 15 times 23?», «what song is this?», «shut down
    the computer at 11 pm», «airplane mode», «extract photos.zip», «speak
    more slowly», «where did I put the insurance letter?», «change the
    wallpaper», «make it brighter» (agent/cap_compute.py, cap_media.py,
    cap_shutdown.py, cap_airplane.py, cap_archives.py, cap_voice.py,
    cap_docsearch.py, cap_extras.py; each module's understand())."""
    from . import (cap_airplane, cap_archives, cap_compute, cap_docsearch, cap_extras, cap_media,
                   cap_shutdown, cap_voice)
    for module in (cap_shutdown, cap_airplane, cap_voice, cap_media, cap_archives, cap_docsearch,
                   cap_extras, cap_compute):
        got = module.understand(t)
        if got:
            return got
    return None


# before the 4.5 rules: «speak more softly» and «softer, only the music» are
# otherwise the system volume, «change the wallpaper of the desktop» an image
# called «of the desktop»
_RULES = _RULES[:_RULES.index(_desktop)] + (_actions_501,) + _RULES[_RULES.index(_desktop):]


def _summary(t):
    """«what did I miss today?» (agent/cap_summary.py; language data:
    summary.json)."""
    from . import cap_summary
    return cap_summary.understand(t)


# right before undo: «what did I miss today?» is not «what did you do today?»
_RULES = _RULES[:_RULES.index(_undo)] + (_summary,) + _RULES[_RULES.index(_undo):]


def _two_versions(text):
    """(lowercase, original case) of the same length: positions found in the
    first one are also valid in the second."""
    import unicodedata
    lower, orig, spacing = [], [], False
    for ch in unicodedata.normalize("NFC", (text or "").replace("’", "'")):
        base = "".join(c for c in unicodedata.normalize("NFD", ch) if unicodedata.category(c) != "Mn") or ch
        if base.isspace():
            if spacing or not lower:
                continue
            spacing, base = True, " "
        else:
            spacing = False
        for b in base:
            lb = b.lower()
            if len(lb) != 1:
                lb = b
            lower.append(lb)
            # the original keeps its accents («café» is typed as written)
            # when the letter has one base letter: the lengths stay equal
            orig.append(ch if len(base) == 1 and not base.isspace() else b)
    return "".join(lower).rstrip(), "".join(orig).rstrip()


_QUOTED = re.compile(r'"[^"]*"|«[^»]*»|“[^”]*”|‘[^’]*’')


def _spans(lower):
    """Where the steps of a request are, as (start, end) in `lower`: split at
    the compound words, never inside quotes («write "come and open" in
    the text field» is one step)."""
    masked = _QUOTED.sub(lambda m: m.group(0)[0] + "\x00" * (len(m.group(0)) - 2) + m.group(0)[-1], lower)
    out, pos = [], 0
    for p in re.split(_W["compound"], masked):
        if not p or not p.strip():
            continue
        k = masked.find(p, pos)
        pos = k + len(p)
        out.append((k, pos))
    return out


def _filler(piece):
    """A piece made only of polite words or of ZETA's name («ZETA, turn on
    the hotspot!» splits at the comma into «zeta» and the command): not a
    step of its own."""
    t = piece.strip(" ,;.!?")
    return not _TRAILING.sub("", _PREAMBLE.sub("", t + " ")).strip(" ,;.!?")


def _steps(lower):
    """The spans of the steps (_spans) without the pieces that are only
    polite words or ZETA's name."""
    return [(k, e) for k, e in _spans(lower) if not _filler(lower[k:e])]


def _one(lower, orig):
    i = 0
    m = _PREAMBLE.match(lower)
    if m:
        i = m.end()
    m = _TRAILING.search(lower, i)
    j = m.start() if m else len(lower)
    t, c = lower[i:j].strip(), orig[i:j].strip()
    for rule in _RULES:
        r = rule(t)
        if r:
            name, args = r
            # names (files, folders, networks, passwords, addresses) as the user wrote them
            for k, v in list(args.items()):
                if isinstance(v, str) and v:
                    pos = t.find(v)
                    if pos >= 0:
                        args[k] = c[pos:pos + len(v)]
            if isinstance(args.get("app"), str) and re.fullmatch(_W["pronoun_object"],
                                                                 args["app"].strip().lower()):
                return None      # «open it» with nothing before it: not an app called «it»
                                 # («tidy this folder» keeps «this»: the folder in view)
            return name, args
    return None


_UNITS = _W["units"]
_TENS = _W["tens"]
# in English: «sixty», «sixty-five» (also «sixty five», joined beforehand)
_UNITS_EN = {"zero": 0, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
             "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_DIGITS_EN = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
_TENS_EN = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
              "eighty": 80, "ninety": 90}


def _value(word):
    """A number written in words -> its value: «sixty-five» -> 65, «hundred» ->
    100, and the same for the Italian number words; None if not a number."""
    p = word.lower()
    if p in _W["hundred_words"]:
        return 100
    if p in _UNITS_EN:
        return _UNITS_EN[p]
    if p in _TENS_EN:
        return _TENS_EN[p]
    d, _t, u = p.partition("-")
    if d in _TENS_EN and u in _DIGITS_EN:
        return _TENS_EN[d] + _DIGITS_EN[u]
    if p in _UNITS and p not in _W["one_words"]:          # «one» alone is an article, not a number
        return _UNITS[p]
    for name, v in _TENS.items():
        root = name[:-1]                       # the tens without their last vowel, joined to a unit
        if p == name:
            return v
        for r in (name, root):
            if p.startswith(r) and p[len(r):] in _UNITS and p[len(r):] not in _W["one_feminine"]:
                return v + _UNITS[p[len(r):]]
    return None


def _numbers_to_digits(text):
    """Voice input writes numbers as words: «at sixty percent» -> «at 60 percent».
    Only after a trigger word («to», «at», «volume»… and the Italian ones) or
    before «percent»: «open two windows» stays as it is."""
    # «sixty five» -> «sixty-five»: a single word
    text = re.sub(r"(?i)\b(%s)\s+(%s)\b" % ("|".join(_TENS_EN), "|".join(_DIGITS_EN)), r"\1-\2", text)
    text = re.sub(r"(?i)\b(?:a|one) hundred\b", "hundred", text)
    words = re.split(r"(\s+)", text)
    triggers = set(_W["triggers"])
    for k in range(0, len(words), 2):
        v = _value(words[k])
        if v is None:
            continue
        preceding = words[k - 2].lower() if k >= 2 else ""
        after = words[k + 2].lower() if k + 2 < len(words) else ""
        if after in ("hundred", "hundreds", "thousand", "thousands", "million", "millions"):
            continue               # «two hundred»: one number, read whole by the rule that needs it
        if preceding in triggers or after == _W["percent_word"] or after.startswith("percent"):
            words[k] = str(v)
    return "".join(words)


def _is_program(name):
    """An installed app or a command called so (and no file with that name
    in the usual folders is meant: files have extensions or several words)."""
    name = _object_name(name).strip()
    if not name or "." in name.rstrip(".") and not name.endswith((".app",)):
        return False
    return bool(S.find_app(name) or shutil.which(name) or shutil.which(name.lower()))


def is_definition_question(text: str) -> bool:
    """«what is a CPU?», «what is RAM for?» (and the same in Italian, see
    understanding.json): a question about what something is, not about how
    it is being used right now."""
    t = S.norm(text or "")
    return bool(re.search(_W["definition_question"], t)) and not re.search(_W["usage_words"], t)


def is_howto_question(text: str) -> bool:
    """«how do I take a screenshot?» (and «how does a piano make sound?»):
    a question on how to do something or how it works, in any language of
    understanding.json, never the command itself."""
    return bool(re.search(_W["howto_question"], S.norm(text or "")))


def not_a_command(text: str) -> bool:
    """A sentence the model must not turn into an action: what something is,
    how to do something, or a statement about the user («my favourite
    colour is green» is not «make the accent colour green»)."""
    return (is_definition_question(text) or is_howto_question(text)
            or bool(re.search(_W["statement_about_me"], S.norm(text or ""))))


def understanding(text: str):
    """[(capability, arguments), ...] or None if the sentence is not a known command."""
    from . import capabilities as C
    found = _understanding(text)
    if found and is_howto_question(text) and any(
            name not in C.REGISTRY or C.REGISTRY[name].risk != "read"
            or name in _W["howto_not_answers"] for name, _args in found):
        # «how do I take a screenshot?» asks how, it is not the command: only
        # answers that change nothing («how can I run Windows programs?»),
        # not a list of what runs now («how do I kill a process?»), and the
        # ready answers about where things are (cap_system.how_to)
        from . import cap_system
        ready = cap_system.understand_last(_two_versions(text)[0])
        return [ready] if ready and ready[0] == "how_to" else None
    return found


def _understanding(text: str):
    # 5.1 a correction right after a command («no, I meant the Work
    # folder») and the requests learned that way, exact words only (cap_learn.py)
    from . import cap_learn
    free = cap_learn.understand(text or "")
    if free:
        return free
    # the command line first, on the sentence as written: a command keeps its
    # case and its «&&» (cap_terminal.py)
    from . import cap_terminal
    free = cap_terminal.understand(text or "")
    if free:
        return free
    # 5.1 rules run by events («when I connect the headphones set the
    # volume to 30%»: not a volume change now) and the morning routine ZETA
    # proposed (cap_rules.py, cap_routines.py)
    from . import cap_rules
    free = cap_rules.understand(text or "")
    if free:
        return free
    # the mail Thunderbird downloaded: «do I have new emails?», «read Marco's
    # email», «reply that ...» after one was read (cap_inbox.py)
    from . import cap_inbox
    free = cap_inbox.understand(text or "")
    if free:
        return free
    # «close it», «do it again», «also Thunderbird», «open it»: about the
    # command ZETA just ran (followup.py)
    from . import followup
    free = followup.understand(_two_versions(_numbers_to_digits(text or ""))[0])
    if free:
        return free
    # «press the Tab key» (not a button called «key») and «a timer for the
    # pasta of 9 minutes» (not a label «the pasta of»): before the two
    # free-text rules below (cap_extras.py)
    from . import cap_extras
    free = cap_extras.understand_first(text or "")
    if free:
        return free
    # the buttons and fields of the window in front: «press Save», «write
    # "Meeting" in the Subject field» (cap_ui.py)
    from . import cap_ui
    free = cap_ui.understand(text or "")
    if free:
        return free
    # reminders, timers, alarms and notes, on the sentence as written:
    # their text is free and must not be split at an «and» (cap_reminders.py)
    from . import cap_reminders
    free = cap_reminders.understand(text or "")
    if free:
        return free
    # calendar events («add an event on Thursday at 10, dentist»), Calendar/Contacts, Photos (cap_calendar.py)
    from . import cap_calendar
    free = cap_calendar.understand(text or "")
    if free:
        return free
    # the selected text (correct, translate, read aloud...) and drafts: free text too (cap_texts.py)
    from . import cap_texts
    free = cap_texts.understand(text or "")
    if free:
        return free
    # emails texts.json does not take («send an email to Marco ...»): free text too (cap_mail.py)
    from . import cap_mail
    free = cap_mail.understand(text or "")
    if free:
        return free
    # sessions and scenes: a scene's list of apps and settings is free text too (cap_resume.py)
    from . import cap_resume
    free = cap_resume.understand(text or "")
    if free:
        return free
    # «12!»: a factorial, read before its «!» goes with the punctuation (cap_compute.py)
    from . import cap_compute
    if cap_compute.FACTORIAL_SIGN.search(text or ""):
        free = cap_compute.understand(text)
        if free:
            return [free]
    if re.search(_W["text_request"], S.norm(text or "")):
        return None        # «translate into English: tomorrow it rains» is a text, not the weather
    lower, orig = _two_versions(_numbers_to_digits(text or ""))
    if not lower:
        return None
    spans = _steps(lower)
    compound, understood = _compound(lower, orig, spans)
    if compound:
        return compound
    # Several steps, and only some of them understood here: half a plan is
    # never run, and neither is one action taken from the whole sentence
    # («create a travel folder on the desktop and then turn up the volume»
    # only turned up the volume; «open firefox and then look up pasta
    # recipes» opened an app called «firefox and then look up...»). The
    # model may still understand the missing pieces (agent.plan_with_model).
    # When no piece is understood on its own, the split was probably a
    # mistake («is game mode active?», said in Italian, splits at its «and»):
    # the whole sentence is read as one command.
    if understood:
        return None
    elliptic = _elliptic(lower, orig, spans)
    if elliptic:
        return elliptic
    whole = _one(lower, orig)
    if whole:
        return [whole]
    # last: a command typed alone («ls -la», «sudo apt update»), only when
    # no rule above knew the sentence (cap_terminal.py)
    return cap_terminal.understand_bare(text or "")


class Plan(list):
    """Several actions from one request: a list of (capability, arguments),
    with `said`, the piece of the sentence each one came from (the plan card
    shows the user's own words, agent.run_all)."""

    def __init__(self, actions=(), said=()):
        super().__init__(actions)
        self.said = list(said)


def pieces(text: str):
    """The pieces of a request with several steps, as [(lower, original)]
    («open firefox, raise the volume and then lock the screen»); None when
    there is only one."""
    lower, orig = _two_versions(_numbers_to_digits(text or ""))
    if not lower:
        return None
    spans = _steps(lower)
    if len(spans) < 2:
        return None
    return [(lower[k:e], orig[k:e]) for k, e in spans]


def _free_piece(orig: str):
    """A piece of a plan that only the free-text rules know: the hands in
    the apps («write ... in the X field», «press enter»), the terminal
    («ping google.com») and timers, alarms, reminders («set a timer for 5
    minutes»). One action, or None."""
    from . import cap_reminders, cap_terminal, cap_ui
    for module in (cap_ui, cap_terminal, cap_reminders):
        got = module.understand(orig)
        if got and len(got) == 1:
            return got[0]
    return None


def one(lower: str, orig: str):
    """One piece of a plan: (capability, arguments) or None."""
    return _free_piece(orig) or _one(lower, orig)


def pronoun(chunk: str, previous):
    """«open it» after an action that created, copied or moved something;
    a piece that reads the step before it (_in_context). `previous`: the
    plan so far (a Plan: its `said` are the user's words of each step)."""
    return _pronoun(chunk, previous) or _in_context(chunk, previous)


def _compound(lower, orig, spans):
    """«open firefox and then close the terminal» -> two actions (only if every
    piece is a recognized command). Returns (plan or None, understood): the
    plan when every piece was understood; `understood` is True when at least
    one piece of a request with several steps was understood on its own."""
    if len(spans) < 2:
        return None, False
    actions, missing = Plan(), False
    for k, e in spans:
        p = lower[k:e]
        # the pronoun first: «open it» would be taken for an app called «it»
        r = pronoun(p, actions) or one(p, orig[k:e])
        if not r:
            missing = True               # every piece is still read: was any understood?
            continue
        actions.append(r)
        actions.said.append(orig[k:e].strip(" ,;"))
    if missing:
        return None, bool(actions)
    return actions, True


def _elliptic(lower, orig, spans):
    """«turn off wifi and bluetooth», «open the calculator and the
    terminal», «lower the brightness and the volume»: the verb of the first
    step is said once. Each further piece (three words at most) gets the
    first one's verb (its first one to three words). Only for actions
    without free names (switches, levels, known apps): «create a folder
    called rock and roll» stays one folder."""
    if len(spans) != 1:
        return None
    cuts = [m.span() for m in re.finditer(_W["ellipsis"], lower) if m.start() > 0]
    if not cuts or len(cuts) >= MAX_PIECES:
        return None
    bounds = [0] + [x for c in cuts for x in c] + [len(lower)]
    pieces = [(lower[a:b].strip(), orig[a:b].strip()) for a, b in zip(bounds[::2], bounds[1::2])]
    if any(not p for p, _o in pieces):
        return None
    first = one(*pieces[0])
    rest = pieces[1:]
    if not first or any(len(p.split()) > 3 for p, _o in rest):
        return None
    words, said = pieces[0][0].split(), pieces[0][1].split()
    for k in range(1, min(3, len(words) - 1) + 1):
        verb, verb_said = " ".join(words[:k]), " ".join(said[:k])
        steps = [one("%s %s" % (verb, p), "%s %s" % (verb_said, o)) for p, o in rest]
        if all(steps) and all(_no_free_name(a) for _n, a in [first] + steps):
            return Plan([first] + steps, [pieces[0][1]] + ["%s %s" % (verb_said, o) for _p, o in rest])
    return None


MAX_PIECES = 4


def _no_free_name(args) -> bool:
    """Arguments that are numbers, switches or an installed app."""
    for k, v in args.items():
        if isinstance(v, str) and v and not (k == "app" and S.find_app(v)):
            return False
    return True


def _in_context(chunk, previous):
    """A piece of a plan that reads the step before it: «look up pasta
    recipes» after opening a browser is a web search; «tidy it» (or an
    Italian verb with a clitic) acts on what the step before named («open the
    downloads folder»)."""
    if not previous:
        return None
    return _web_search_after(chunk, previous[-1]) or _on_object(chunk, previous)


def _web_search_after(chunk, step):
    name, args = step
    m = re.fullmatch(_W["web_search"], chunk.strip())
    if not (m and name == "open_application" and re.fullmatch(_W["browsers"], str(args.get("app", "")).lower())):
        return None
    return "search_web", {"query": m.group("q").strip(), "engine": "duckduckgo"}


def _on_object(chunk, previous):
    """The piece again with its «it» (or Italian clitic: «mettila») replaced
    by the previous step's object, kept only when a rule understands it and
    acts on that object."""
    said = list(getattr(previous, "said", None) or [])
    obj = said[-1].split(None, 1)[1] if said and len(said[-1].split()) > 1 else ""
    if not obj:
        return None
    chunk = chunk.strip()
    candidates = []
    if re.search(_W["object_word"], chunk):
        candidates.append(re.sub(_W["object_word"], lambda _m: obj, chunk, count=1))   # obj is the user's text
    m = re.match(_W["object_clitic"], chunk)
    if m:
        verb, rest = m.group("verb"), m.group("rest").strip()
        candidates += ["%s %s %s" % (verb, rest, obj), "%s %s %s" % (verb, obj, rest)]
    key = [w for w in S.norm(obj).split() if len(w) > 2]
    for text in candidates:
        text = " ".join(text.split())
        r = one(text.lower(), text)
        if r and key and any(w in S.norm(str(v)) for v in r[1].values() if isinstance(v, str) for w in key):
            return r
    return None


def _pronoun(chunk, previous):
    """«...and then open it»: open exactly what was just created, copied or
    moved (with the exact path, not by searching for it by name)."""
    if not previous or not re.fullmatch(_W["pronoun"], chunk.strip()):
        return None
    name, args = previous[-1]
    from . import capabilities as C
    if name in ("create_folder", "create_file"):
        base = C.folder_of(args.get("location") or "home") or S.HOME
        path = os.path.join(base, args.get("name", ""))
    elif name in ("copy_item", "move_item"):
        base = C.folder_of(args.get("destination", ""))
        if not base:
            return None
        path = os.path.join(base, os.path.basename(args.get("item", "")))
    elif name == "find_in_files":
        return "open_found", {"number": 1}       # the first file found (cap_documents.py)
    else:
        return None
    return ("open_folder", {"folder": path}) if name == "create_folder" else \
        ("open_file", {"item": path})
