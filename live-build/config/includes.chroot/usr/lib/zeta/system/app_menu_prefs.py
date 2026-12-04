# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's choices for the app menu (ZETA RAYS logo in the bar).

~/.config/zeta/app-menu.json holds two lists of app ids (.desktop ids):

    {"favorites": ["firefox-esr.desktop", ...], "order": ["...", ...]}

"favorites" is what the Favorites chip shows; "order" is the order the user
gave the icons by dragging them (apps not in it follow, alphabetically).
A missing, unreadable or broken file means no favorites and alphabetical
order: the menu never fails because of it.

Pure logic only (no GTK): the launcher imports it, the tests too.
"""
import json
import os

PATH = os.path.expanduser("~/.config/zeta/app-menu.json")
MAX_IDS = 2000          # a sane cap: the file is read every time the menu opens

# Category chips: key -> freedesktop categories (main and additional ones).
# An app belongs to every chip whose set it touches; an app that touches
# none of them is in "other".
CATEGORIES = [
    ("system", {"System", "Settings", "Monitor", "PackageManager", "TerminalEmulator",
                "FileManager", "Security", "HardwareSettings", "DesktopSettings",
                "Filesystem", "Emulator"}),
    ("internet", {"Network", "WebBrowser", "Email", "Chat", "InstantMessaging",
                  "IRCClient", "FileTransfer", "P2P", "RemoteAccess", "News", "Feed"}),
    ("office", {"Office", "TextEditor", "Viewer", "Calculator", "Utility", "Archiving",
                "Compression", "WordProcessor", "Spreadsheet", "Presentation",
                "Calendar", "ContactManagement", "Dictionary", "Publishing", "Finance"}),
    ("development", {"Development", "IDE", "Debugger", "RevisionControl", "WebDevelopment",
                     "Building", "GUIDesigner", "Profiling", "Translation"}),
    ("multimedia", {"AudioVideo", "Audio", "Video", "Graphics", "Player", "Photography",
                    "Recorder", "Music", "2DGraphics", "3DGraphics", "RasterGraphics",
                    "VectorGraphics", "Scanning", "TV"}),
    ("games", {"Game", "ActionGame", "AdventureGame", "ArcadeGame", "BoardGame",
               "BlocksGame", "CardGame", "KidsGame", "LogicGame", "RolePlaying",
               "Shooter", "Simulation", "SportsGame", "StrategyGame"}),
    ("education", {"Education", "Science", "Math", "Astronomy", "Biology", "Chemistry",
                   "Physics", "Geography", "Geology", "Geoscience", "Languages",
                   "Literature", "ComputerScience", "DataVisualization", "Electronics",
                   "Engineering", "History", "NumericalAnalysis", "MedicalSoftware",
                   "Robotics", "ArtificialIntelligence"}),
]
CATEGORY_KEYS = [k for k, _s in CATEGORIES] + ["other"]


def groups_of(categories):
    """The chip keys an app with these .desktop categories belongs to."""
    cats = set(categories or ())
    out = {key for key, members in CATEGORIES if cats & members}
    return out or {"other"}


def _ids(value):
    """A clean list of ids: strings only, no blanks, no duplicates, capped."""
    out, seen = [], set()
    if not isinstance(value, list):
        return out
    for v in value:
        if isinstance(v, str) and v.strip() and v not in seen and len(v) < 512:
            seen.add(v)
            out.append(v)
            if len(out) >= MAX_IDS:
                break
    return out


def clean(d):
    """Only the known keys, each one valid; anything else is dropped."""
    if not isinstance(d, dict):
        d = {}
    return {"favorites": _ids(d.get("favorites")), "order": _ids(d.get("order"))}


def load(path=None):
    try:
        with open(path or PATH, encoding="utf-8") as f:
            return clean(json.load(f))
    except (OSError, ValueError):
        return clean(None)


def save(prefs, path=None):
    """Atomic write; returns True when the file changed. OSError goes up."""
    path = path or PATH
    text = json.dumps(clean(prefs), indent=2) + "\n"
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


# ---------------------------------------------------------------- favorites
def is_favorite(prefs, app_id):
    return app_id in prefs.get("favorites", ())


def set_favorite(prefs, app_id, on):
    """A new prefs dict with app_id added to (at the end) or removed from favorites."""
    out = clean(prefs)
    favs = [f for f in out["favorites"] if f != app_id]
    if on:
        favs.append(app_id)
    out["favorites"] = favs
    return out


# -------------------------------------------------------------------- order
def rank(prefs):
    """app id -> position in the user's order."""
    return {app_id: i for i, app_id in enumerate(prefs.get("order", ()))}


def sort_key(ranks, app_id, name_key):
    """Apps the user placed come first, in that order; the others follow,
    sorted by name_key (a collation key of the name)."""
    i = ranks.get(app_id)
    return (0, i, "") if i is not None else (1, 0, name_key)


def move_before(shown, moved, target):
    """The new order after dropping `moved` on `target`.

    shown: the ids as the menu shows them now (All view, no search).
    The dropped app goes right before the target; target None (or unknown)
    puts it at the end. Dropping an app on itself changes nothing.
    """
    ids = [i for i in shown if i != moved]
    if moved == target or moved not in shown:
        return list(shown)
    if target in ids:
        ids.insert(ids.index(target), moved)
    else:
        ids.append(moved)
    return ids


def with_order(prefs, order):
    out = clean(prefs)
    out["order"] = _ids(list(order))
    return out


def reset_order(prefs):
    return with_order(prefs, [])


def has_custom_order(prefs):
    return bool(prefs.get("order"))
