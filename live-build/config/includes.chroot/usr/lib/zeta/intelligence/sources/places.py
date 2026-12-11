# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: the place the weather is told for.

The place is a city the user names: in the question («in Milan»), in the
answer to «For which city?» (asked once, then saved) or in Settings › AI ›
Today's Facts. It is never guessed from the network address.

A name becomes coordinates with the place-name service of the weather
provider (weather.json, "service"): only the name and the two-letter
language of the question are sent (the language lets a town be found by the
name it has in that language, and gives the region and country back in it).
The saved place is ~/.config/zeta/place.json: name, latitude, longitude,
timezone (plus region and country, for display), with the coordinates
rounded to two decimals, which is all the forecast needs.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from dataclasses import asdict, dataclass

from i18n import tr
from i18n_data import load

from .. import websearch
from ..providers.base import CancelToken, Canceled, get_json
from . import net

PLACE_FILE = os.path.expanduser("~/.config/zeta/place.json")
_SERVICE = load("weather")["service"]
GEOCODING_URL = _SERVICE["geocoding"]
GEOCODING_SITE = _SERVICE["site"]
TIMEOUT = 5.0
MAX_BYTES = 256 * 1024
MAX_NAME = 60
_HEADERS = {"User-Agent": websearch.USER_AGENT, "Accept": "application/json"}


class PlaceError(Exception):
    """A readable reason why a place could not be found or saved. kind:
    "unknown" (no such place), "name" (not a place name), "offline"."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class Place:
    name: str
    latitude: float
    longitude: float
    timezone: str = ""
    region: str = ""
    country: str = ""

    def label(self) -> str:
        """«Paris (Texas, United States)»."""
        where = ", ".join(x for x in (self.region, self.country) if x and x != self.name)
        return "%s (%s)" % (self.name, where) if where else self.name


def _valid(name, lat, lon) -> bool:
    return (isinstance(name, str) and bool(name.strip()) and
            isinstance(lat, (int, float)) and not isinstance(lat, bool) and -90 <= lat <= 90 and
            isinstance(lon, (int, float)) and not isinstance(lon, bool) and -180 <= lon <= 180)


def _text(value, limit: int = 80) -> str:
    """A name from a file or from the service: one line, bounded."""
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c for c in value if c.isprintable()).split())[:limit]


# ------------------------------------------------------------ the saved place
def load(path: str | None = None) -> Place | None:
    """The saved place; None when there is none (or the file is damaged)."""
    try:
        with open(path or PLACE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not _valid(data.get("name"), data.get("latitude"),
                                                data.get("longitude")):
        return None
    return Place(_text(data["name"]), round(float(data["latitude"]), 2), round(float(data["longitude"]), 2),
                 _text(data.get("timezone"), 64), _text(data.get("region")), _text(data.get("country")))


def save(place: Place, path: str | None = None) -> None:
    """Write the place (private to the user, replaced in one step)."""
    path = path or PLACE_FILE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = asdict(place)
    data["latitude"], data["longitude"] = round(place.latitude, 2), round(place.longitude, 2)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def forget(path: str | None = None) -> None:
    try:
        os.remove(path or PLACE_FILE)
    except OSError:
        pass


# ------------------------------------------------------------------ the name
_NAME_OK = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ '’.\-])*$")


def clean_name(text: str) -> tuple[str, str]:
    """(name, hint) of a place as the user wrote it: «Paris, Texas» is the
    name «Paris» and the hint «Texas». ("", "") when the text is not a place
    name: only names of towns are ever sent, so anything with digits (a
    street address, a postal code, a phone number), an e-mail or web address,
    or longer than a name is refused here."""
    t = " ".join((text or "").replace("’", "'").split()).strip(" .,;:!?\"“”«»")
    name, _comma, hint = t.partition(",")
    name, hint = name.strip(), hint.strip(" ,")
    if not name or len(name) > MAX_NAME or len(name.split()) > 5 or not _NAME_OK.match(name):
        return "", ""
    if hint and (len(hint) > MAX_NAME or not _NAME_OK.match(hint)):
        hint = ""
    return name, hint


def parse_geocoding(data, hint: str = "") -> list[Place]:
    """The places in a reply of the geocoding service, best first. With a
    hint («Texas», «US»), the places in that region or country come first."""
    results = data.get("results") if isinstance(data, dict) else None
    out = []
    for r in results if isinstance(results, list) else []:
        if not isinstance(r, dict) or not _valid(r.get("name"), r.get("latitude"), r.get("longitude")):
            continue
        place = Place(_text(r["name"]), round(float(r["latitude"]), 2), round(float(r["longitude"]), 2),
                      _text(r.get("timezone"), 64), _text(r.get("admin1")), _text(r.get("country")))
        code = _text(r.get("country_code"), 3)
        wanted = hint.casefold()
        match = bool(wanted) and wanted in (place.region.casefold(), place.country.casefold(),
                                            code.casefold())
        out.append((0 if match else 1, len(out), place))
    return [p for _rank, _i, p in sorted(out, key=lambda x: x[:2])]


def geocode(text: str, lang: str = "en", token: CancelToken | None = None, count: int = 5) -> list[Place]:
    """The places called `text`, best first. Raises PlaceError."""
    name, hint = clean_name(text)
    if not name:
        raise PlaceError("name", tr("“{name}” doesn't look like the name of a town. Tell me just "
                                    "the town, for example “Milan”.").format(name=(text or "").strip()[:40]))
    params = {"name": name, "count": str(max(1, min(10, count))), "format": "json"}
    if re.fullmatch(r"[a-z]{2}", lang or ""):
        params["language"] = lang
    url = GEOCODING_URL + "?" + urllib.parse.urlencode(params)
    try:
        with websearch.network(GEOCODING_SITE):
            data = get_json(url, _HEADERS, timeout=TIMEOUT, max_bytes=MAX_BYTES, token=token)
    except Canceled:
        raise
    except (OSError, ValueError) as e:
        raise PlaceError("offline", net.explain(_SERVICE["name"], e)) from None
    places = parse_geocoding(data, hint)
    if not places:
        raise PlaceError("unknown", tr("I can't find a place called “{name}”. Check the spelling, "
                                       "or try a larger town nearby.").format(name=name))
    return places


# ---------------------------------------------- «For which city?», asked once
# The weather was asked and no place is known: ZETA asks, and the next message,
# if it is a place name, answers the question that was left open.
PENDING_SECONDS = 180.0
_pending: dict = {}


def ask_city(when: str = "", aspect: str = "") -> None:
    _pending.clear()
    _pending.update(when=when, aspect=aspect, time=time.monotonic())


def pending(now: float | None = None) -> dict | None:
    """The open question ({when, aspect}), while it is recent."""
    if not _pending:
        return None
    if (time.monotonic() if now is None else now) - _pending["time"] > PENDING_SECONDS:
        _pending.clear()
        return None
    return dict(_pending)


def answered() -> None:
    _pending.clear()
