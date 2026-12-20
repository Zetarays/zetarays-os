# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: the weather.

The forecast comes from the free weather service named in weather.json
("service": no key; free for uses that are not commercial; data under
CC BY 4.0, so every answer ends with the credit to the service). What is sent: the
coordinates of the place rounded to two decimals, nothing else (the time
zone is worked out by the service from the coordinates, the units are
converted here).

The sentences are composed here, by code, from the numbers of the forecast:
the local model is small and, asked for a forecast, invents one. It only
ever sees the weather as a Source (as_source), for the questions that follow
(«so do I need a coat?»).

A forecast is kept for 30 minutes, in memory and in ~/.cache/zeta/weather.json,
so asking again does not query the service again. When the service can't be
reached, a forecast read less than six hours ago is still told, saying when
it was read.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from i18n import tr
from i18n_data import load
from system import load_json

from .. import websearch
from ..providers.base import CancelToken, Canceled, get_json
from . import net
from .places import Place

_W = load("weather")

SERVICE = _W["service"]["name"]             # as it is credited
FORECAST_URL = _W["service"]["forecast"]
SITE = _W["service"]["site"]
SOURCE_URL = _W["service"]["home"]
TIMEOUT = 5.0
MAX_BYTES = 256 * 1024
TTL = 30 * 60                     # a forecast is fresh for half an hour
STALE_OK = 6 * 3600               # offline: an older one is told, with its time
DAYS = 8                          # today and the next seven
CACHE_FILE = os.path.expanduser("~/.cache/zeta/weather.json")
CACHE_ENTRIES = 8
_CURRENT = ("temperature_2m,apparent_temperature,is_day,precipitation,weather_code,"
            "wind_speed_10m,wind_direction_10m")
_DAILY = ("weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
          "precipitation_sum,wind_speed_10m_max,wind_direction_10m_dominant,sunrise,sunset")


class WeatherError(Exception):
    """A readable reason why there is no forecast."""


def attribution() -> str:
    """The credit the data license asks for (CC BY 4.0)."""
    return tr("Weather data by {service}").format(service=_W["service"]["credit"])


# ------------------------------------------------------------------ the data
@dataclass
class Now:
    code: int | None = None
    temperature: float | None = None
    feels: float | None = None
    wind: float | None = None
    wind_from: float | None = None
    precipitation: float | None = None


@dataclass
class Day:
    date: str                     # ISO, in the time zone of the place
    code: int | None = None
    high: float | None = None
    low: float | None = None
    rain_chance: float | None = None      # percent
    rain_amount: float | None = None      # millimetres
    wind: float | None = None             # km/h, the day's maximum
    wind_from: float | None = None        # degrees
    sunrise: str = ""                     # HH:MM, local to the place
    sunset: str = ""


@dataclass
class Forecast:
    place: str
    fetched: float                # time.time() of the reading
    timezone: str = ""
    local_date: str = ""          # the date at the place when it was read
    now: Now | None = None
    days: list = field(default_factory=list)


def _number(value, low: float, high: float) -> float | None:
    """A measurement, or None when it is missing or out of this world."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if low <= value <= high else None


def _code(value) -> int | None:
    n = _number(value, 0, 99)
    return int(n) if n is not None else None


def _clock(value) -> str:
    m = re.fullmatch(r"\d{4}-\d\d-\d\dT(\d\d:\d\d)(?::\d\d)?", value) if isinstance(value, str) else None
    return m.group(1) if m else ""


def parse(data, place: str, fetched: float | None = None) -> Forecast:
    """A reply of the forecast service as a Forecast. ValueError when the
    reply is not what was asked for (the numbers would be misread)."""
    if not isinstance(data, dict) or not isinstance(data.get("daily"), dict):
        raise ValueError("not a forecast")
    daily, units = data["daily"], data.get("daily_units") or {}
    if (units.get("temperature_2m_max", "°C") != "°C" or units.get("wind_speed_10m_max", "km/h") != "km/h"
            or units.get("precipitation_sum", "mm") != "mm"):
        raise ValueError("unexpected units")
    dates = daily.get("time")
    if not isinstance(dates, list) or not dates:
        raise ValueError("no days")

    def column(name):
        values = daily.get(name)
        return values if isinstance(values, list) and len(values) == len(dates) else [None] * len(dates)

    codes, highs, lows = column("weather_code"), column("temperature_2m_max"), column("temperature_2m_min")
    chances, amounts = column("precipitation_probability_max"), column("precipitation_sum")
    winds, wind_dirs = column("wind_speed_10m_max"), column("wind_direction_10m_dominant")
    rises, sets = column("sunrise"), column("sunset")
    days = []
    for i, day in enumerate(dates[:16]):
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
            raise ValueError("bad date")
        days.append(Day(day, _code(codes[i]), _number(highs[i], -90, 65), _number(lows[i], -90, 65),
                        _number(chances[i], 0, 100), _number(amounts[i], 0, 2000),
                        _number(winds[i], 0, 500), _number(wind_dirs[i], 0, 360),
                        _clock(rises[i]), _clock(sets[i])))
    now, local_date = None, ""
    current = data.get("current")
    if isinstance(current, dict):
        cu = data.get("current_units") or {}
        if cu.get("temperature_2m", "°C") == "°C" and cu.get("wind_speed_10m", "km/h") == "km/h":
            now = Now(_code(current.get("weather_code")), _number(current.get("temperature_2m"), -90, 65),
                      _number(current.get("apparent_temperature"), -110, 80),
                      _number(current.get("wind_speed_10m"), 0, 500),
                      _number(current.get("wind_direction_10m"), 0, 360),
                      _number(current.get("precipitation"), 0, 500))
            if now.temperature is None:
                now = None
        stamp = current.get("time")
        if isinstance(stamp, str) and re.match(r"\d{4}-\d\d-\d\dT", stamp):
            local_date = stamp[:10]
    zone = data.get("timezone")
    return Forecast(place, time.time() if fetched is None else fetched,
                    zone if isinstance(zone, str) else "", local_date or days[0].date, now, days)


# ------------------------------------------------------------- the reading
_memory: dict = {}                # "lat,lon" -> (fetched, raw reply)


def _key(place: Place) -> str:
    return "%.2f,%.2f" % (place.latitude, place.longitude)


def request_url(place: Place) -> str:
    """The address asked: the rounded coordinates and what to return."""
    params = {"latitude": "%.2f" % place.latitude, "longitude": "%.2f" % place.longitude,
              "current": _CURRENT, "daily": _DAILY, "timezone": "auto", "forecast_days": str(DAYS)}
    return FORECAST_URL + "?" + urllib.parse.urlencode(params, safe=",")


def _disk(path: str | None = None) -> dict:
    entries = load_json(path or CACHE_FILE, {}).get("entries")
    return entries if isinstance(entries, dict) else {}


def _store(key: str, fetched: float, raw: dict, path: str | None = None) -> None:
    path = path or CACHE_FILE
    entries = _disk(path)
    entries[key] = {"fetched": fetched, "data": raw}
    newest = sorted(entries.items(), key=lambda kv: -float(kv[1].get("fetched", 0)
                                                           if isinstance(kv[1], dict) else 0))
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump({"version": 1, "entries": dict(newest[:CACHE_ENTRIES])}, f)
    except OSError:
        pass                                   # the cache is a convenience


def _cached(key: str, max_age: float, path: str | None = None):
    """(fetched, raw) of a reading at most max_age seconds old, or None."""
    now = time.time()
    hit = _memory.get(key)
    if hit is None:
        entry = _disk(path).get(key)
        if isinstance(entry, dict) and isinstance(entry.get("fetched"), (int, float)) \
                and isinstance(entry.get("data"), dict):
            hit = (float(entry["fetched"]), entry["data"])
    if hit is not None and 0 <= now - hit[0] <= max_age:
        return hit
    return None


def get(place: Place, token: CancelToken | None = None, cache_file: str | None = None) -> tuple[Forecast, bool]:
    """(forecast, stale) for a place. stale: the service could not be
    reached and this is an earlier reading (at most STALE_OK old). Raises
    WeatherError when there is nothing to tell."""
    key = _key(place)
    hit = _cached(key, TTL, cache_file)
    if hit is not None:
        try:
            return parse(hit[1], place.name, hit[0]), False
        except ValueError:
            pass
    try:
        with websearch.network(SITE):
            raw = get_json(request_url(place), websearch.JSON_HEADERS, timeout=TIMEOUT, max_bytes=MAX_BYTES,
                           token=token)
        forecast = parse(raw, place.name)
    except Canceled:
        raise
    except (OSError, ValueError) as e:
        old = _cached(key, STALE_OK, cache_file)
        if old is not None:
            try:
                return parse(old[1], place.name, old[0]), True
            except ValueError:
                pass
        raise WeatherError(net.explain(SERVICE, e)) from None
    _memory[key] = (forecast.fetched, raw)
    _store(key, forecast.fetched, raw, cache_file)
    return forecast, False


# ------------------------------------------------------------------- units
@dataclass
class Units:
    fahrenheit: bool = False
    miles: bool = False
    inches: bool = False
    twelve_hours: bool = False


def units(environ=None) -> Units:
    """The units people read in the country of the locale (LC_MEASUREMENT,
    else the language setting): Fahrenheit, miles an hour and inches in the
    United States, miles an hour in the United Kingdom, metric elsewhere."""
    env = os.environ if environ is None else environ
    country = ""
    for var in ("LC_ALL", "LC_MEASUREMENT", "LANG"):
        m = re.match(r"[a-z]{2,3}_([A-Z]{2})", env.get(var, "") or "")
        if m:
            country = m.group(1)
            break
    if country in _W["imperial"]:
        return Units(True, True, True, country == "US")
    return Units(miles=country in _W["miles"])


def _round(value: float) -> int:
    n = int(round(value))
    return 0 if n == 0 else n                  # never "-0"


def temperature(celsius: float, u: Units) -> str:
    if u.fahrenheit:
        return "%d°F" % _round(celsius * 9 / 5 + 32)
    return "%d°C" % _round(celsius)


def speed(kmh: float, u: Units) -> str:
    if u.miles:
        return "%d mph" % _round(kmh * 0.621371)
    return "%d km/h" % _round(kmh)


def amount(mm: float, u: Units) -> str:
    if u.inches:
        return "%.1f in" % (mm / 25.4)
    return "%d mm" % max(1, _round(mm))


def clock(hhmm: str, u: Units) -> str:
    if not u.twelve_hours or not hhmm:
        return hhmm
    hours, minutes = int(hhmm[:2]), hhmm[3:]
    return "%d:%s %s" % (hours % 12 or 12, minutes, "AM" if hours < 12 else "PM")


# ------------------------------------------------------------------- words
def sky(code: int | None) -> str:
    """The words for a WMO weather code."""
    words = {
        "clear": tr("clear sky"),
        "mainly_clear": tr("mostly clear"),
        "partly_cloudy": tr("partly cloudy"),
        "overcast": tr("overcast"),
        "fog": tr("fog"),
        "light_drizzle": tr("light drizzle"),
        "drizzle": tr("drizzle"),
        "freezing_drizzle": tr("freezing drizzle"),
        "light_rain": tr("light rain"),
        "rain": tr("rain"),
        "heavy_rain": tr("heavy rain"),
        "freezing_rain": tr("freezing rain"),
        "light_snow": tr("light snow"),
        "snow": tr("snow"),
        "heavy_snow": tr("heavy snow"),
        "snow_grains": tr("snow grains"),
        "light_showers": tr("light showers"),
        "showers": tr("showers"),
        "heavy_showers": tr("heavy showers"),
        "snow_showers": tr("snow showers"),
        "thunderstorm": tr("thunderstorm"),
        "thunderstorm_hail": tr("thunderstorm with hail"),
    }
    return words.get(_W["codes"].get(str(code), ""), tr("conditions not available"))


def _snowy(code: int | None) -> bool:
    return "snow" in _W["codes"].get(str(code), "")


def wind_from(degrees: float) -> str:
    names = (tr("from the north"), tr("from the north-east"), tr("from the east"),
             tr("from the south-east"), tr("from the south"), tr("from the south-west"),
             tr("from the west"), tr("from the north-west"))
    return names[int((degrees % 360) / 45 + 0.5) % 8]


def weekday(day: date) -> str:
    return (tr("Monday"), tr("Tuesday"), tr("Wednesday"), tr("Thursday"), tr("Friday"),
            tr("Saturday"), tr("Sunday"))[day.weekday()]


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


# ----------------------------------------------------------- the sentences
CALM = 6.0            # km/h: below this there is no wind to speak of
WINDY = 30.0          # km/h: from here the wind is worth a word in any answer


def _span(day: Day, u: Units) -> str:
    if day.low is not None and day.high is not None:
        return tr("from {low} to {high}").format(low=temperature(day.low, u), high=temperature(day.high, u))
    if day.high is not None:
        return tr("up to {high}").format(high=temperature(day.high, u))
    if day.low is not None:
        return tr("down to {low}").format(low=temperature(day.low, u))
    return ""


def _rain_line(day: Day, u: Units) -> str:
    if day.rain_chance is None:
        return ""
    p = _round(day.rain_chance)
    if _snowy(day.code):
        line = (tr("Snow is unlikely ({percent}%).") if p < 20 else
                tr("Some chance of snow ({percent}%).") if p < 50 else
                tr("Snow is likely ({percent}%).") if p < 80 else
                tr("Snow is almost certain ({percent}%)."))
    else:
        line = (tr("Rain is unlikely ({percent}%).") if p < 20 else
                tr("Some chance of rain ({percent}%).") if p < 50 else
                tr("Rain is likely ({percent}%).") if p < 80 else
                tr("Rain is almost certain ({percent}%)."))
    line = line.format(percent=p)
    if p >= 20 and day.rain_amount is not None and day.rain_amount >= 1:
        line += " " + tr("About {amount} expected.").format(amount=amount(day.rain_amount, u))
    return line


def _wind_line(value: float | None, direction: float | None, u: Units, peak: bool) -> str:
    if value is None:
        return ""
    if value < CALM:
        return tr("Almost no wind.")
    text = tr("Wind up to {speed}") if peak else tr("Wind at {speed}")
    text = text.format(speed=speed(value, u))
    if direction is not None:
        text += ", " + wind_from(direction)
    return text + "."


def _sun_line(day: Day, u: Units) -> str:
    if day.sunrise and day.sunset:
        return tr("Sunrise at {sunrise}, sunset at {sunset}.").format(
            sunrise=clock(day.sunrise, u), sunset=clock(day.sunset, u))
    return ""


def _now_line(fc: Forecast, u: Units) -> str:
    n = fc.now
    if n is None or n.temperature is None:
        return ""
    values = {"place": fc.place, "sky": sky(n.code), "temperature": temperature(n.temperature, u)}
    if n.feels is not None and temperature(n.feels, u) != values["temperature"]:
        return tr("Now in {place}: {sky}, {temperature} (feels like {feels}).").format(
            feels=temperature(n.feels, u), **values)
    return tr("Now in {place}: {sky}, {temperature}.").format(**values)


def _head(day: Day, today: date, place: str) -> str:
    d = date.fromisoformat(day.date)
    if d == today:
        return tr("Today in {place}").format(place=place)
    if d == today + timedelta(days=1):
        return tr("Tomorrow in {place}").format(place=place)
    return _capital(tr("{day} in {place}").format(day="%s %d" % (weekday(d), d.day), place=place))


def _day_line(day: Day, today: date, place: str, u: Units, short: bool = False) -> str:
    """«Tomorrow in Milan: overcast, from 0°C to 7°C.»; short: «Today:
    mostly clear, from -2°C to 7°C.» after a sentence that named the place."""
    d = date.fromisoformat(day.date)
    if short:
        head = (tr("Today") if d == today else tr("Tomorrow") if d == today + timedelta(days=1)
                else _capital("%s %d" % (weekday(d), d.day)))
    else:
        head = _head(day, today, place)
    parts = [x for x in (sky(day.code), _span(day, u)) if x]
    return "%s: %s." % (head, ", ".join(parts))


def local_today(fc: Forecast, now: datetime | None = None) -> date:
    """Today's date at the place of the forecast."""
    if now is None and fc.timezone:
        try:
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo(fc.timezone)).date()
        except Exception:  # noqa: BLE001 - no zone data: the date of the reading
            pass
    if now is not None:
        return now.date()
    try:
        return date.fromisoformat(fc.local_date)
    except ValueError:
        return date.today()


def _find(fc: Forecast, day: date) -> Day | None:
    iso = day.isoformat()
    return next((d for d in fc.days if d.date == iso), None)


def pick_days(fc: Forecast, when: str, today: date) -> list:
    """The days a request is about: "" / now / today, tomorrow, day_after,
    week, weekend, a weekday ("0" Monday … "6" Sunday)."""
    if when in ("", "now", "today"):
        wanted = [today]
    elif when == "tomorrow":
        wanted = [today + timedelta(days=1)]
    elif when == "day_after":
        wanted = [today + timedelta(days=2)]
    elif when == "week":
        wanted = [today + timedelta(days=i) for i in range(7)]
    elif when == "weekend":
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        wanted = [today] if today.weekday() == 6 else [saturday, saturday + timedelta(days=1)]
    elif when in ("0", "1", "2", "3", "4", "5", "6"):
        wanted = [today + timedelta(days=(int(when) - today.weekday()) % 7)]
    else:
        wanted = [today]
    return [d for d in (_find(fc, w) for w in wanted) if d is not None]


def compose(fc: Forecast, when: str = "", aspect: str = "", u: Units | None = None,
            today: date | None = None, credit: bool = True) -> str:
    """The answer, in the user's language, from the numbers of the forecast.

    when: see pick_days. aspect: "" (the weather), rain, wind, sun,
    temperature. Nothing is said that the forecast does not hold: a missing
    number leaves its sentence out."""
    u = u or units()
    today = today or local_today(fc)
    days = pick_days(fc, when, today)
    if not days:
        return tr("I only have the forecast for {place} up to {day}.").format(
            place=fc.place, day=_last_day(fc))
    lines = []
    if when in ("week", "weekend") and len(days) > 1:
        lines.append(tr("The weekend in {place}:").format(place=fc.place) if when == "weekend"
                     else tr("The next days in {place}:").format(place=fc.place))
        for day in days:
            d = date.fromisoformat(day.date)
            name = (tr("Today") if d == today else tr("Tomorrow") if d == today + timedelta(days=1)
                    else _capital("%s %d" % (weekday(d), d.day)))
            bits = [x for x in (sky(day.code), _span(day, u)) if x]
            if aspect == "wind" and day.wind is not None:
                bits.append(tr("wind up to {speed}").format(speed=speed(day.wind, u)))
            elif aspect == "sun" and day.sunrise and day.sunset:
                bits.append(tr("sun from {sunrise} to {sunset}").format(
                    sunrise=clock(day.sunrise, u), sunset=clock(day.sunset, u)))
            elif day.rain_chance is not None:
                bits.append((tr("snow {percent}%") if _snowy(day.code) else tr("rain {percent}%")).format(
                    percent=_round(day.rain_chance)))
            lines.append("%s: %s." % (name, ", ".join(bits)))
    else:
        day = days[0]
        is_today = date.fromisoformat(day.date) == today
        now_line = _now_line(fc, u) if is_today and when in ("", "now", "today") else ""
        sentences = []
        if aspect == "rain":
            falling = ""
            if now_line and fc.now.precipitation is not None and fc.now.precipitation > 0:
                falling = (tr("It is snowing in {place} right now.") if _snowy(fc.now.code)
                           else tr("It is raining in {place} right now.")).format(place=fc.place)
            sentences = [falling, _rain_line(day, u), now_line if when == "now" else "",
                         _day_line(day, today, fc.place, u)]
        elif aspect == "wind":
            current = fc.now if now_line else None
            sentences = [_capital(_head(day, today, fc.place)) + ":",
                         _wind_line(current.wind, current.wind_from, u, False) if current and when == "now"
                         else _wind_line(day.wind, day.wind_from, u, True)]
            if not sentences[1]:
                sentences = [_day_line(day, today, fc.place, u)]
        elif aspect == "sun":
            sentences = [_capital(_head(day, today, fc.place)) + ":", _sun_line(day, u)]
            if not sentences[1]:
                sentences = [tr("I don't have the times of sunrise and sunset for {place}.").format(
                    place=fc.place)]
        else:                                  # the weather, or the temperature
            if now_line:
                sentences.append(now_line)
            if not (now_line and when == "now"):
                sentences.append(_day_line(day, today, fc.place, u, short=bool(now_line)))
                if aspect != "temperature":
                    sentences.append(_rain_line(day, u))
                    if day.wind is not None and day.wind >= WINDY:
                        sentences.append(_wind_line(day.wind, day.wind_from, u, True))
            elif aspect != "temperature" and fc.now and fc.now.wind is not None and fc.now.wind >= WINDY:
                sentences.append(_wind_line(fc.now.wind, fc.now.wind_from, u, False))
        lines.append(" ".join(s for s in sentences if s))
    if credit:
        lines.append(attribution())
    return "\n".join(lines)


def _last_day(fc: Forecast) -> str:
    d = date.fromisoformat(fc.days[-1].date)
    return "%s %d" % (weekday(d), d.day)


def stale_note(fc: Forecast) -> str:
    """Said with a forecast that could not be refreshed."""
    return tr("(I couldn't reach {service}: this is the forecast read at {time}.)").format(
        service=SERVICE, time=time.strftime("%H:%M", time.localtime(fc.fetched)))


def as_source(fc: Forecast, u: Units | None = None, today: date | None = None):
    """The forecast as a Source for the model: the same sentences, never
    kept for later (tomorrow it would be wrong)."""
    u = u or units()
    today = today or local_today(fc)
    text = "\n".join(x for x in (_now_line(fc, u), compose(fc, "week", "", u, today, credit=False)) if x)
    return websearch.Source(title=tr("Weather forecast for {place}").format(place=fc.place),
                            url=SOURCE_URL, snippet=text,
                            retrieved=time.strftime("%Y-%m-%d", time.localtime(fc.fetched)),
                            site=SITE, keep=False)


# --------------------------------------------------- what the user asked for
_ASK = [re.compile(p) for p in _W["ask"]]
_NOT = re.compile(_W["not_weather"])
_ASPECT = {name: re.compile(p) for name, p in _W["aspect"].items()}
_WHEN = {name: re.compile(p) for name, p in _W["when"].items()}
_WEEKDAYS = [re.compile(r"\b(?:%s)\b" % p) for p in _W["weekdays"]]
_PREP = re.compile(_W["place_prep"])
_PREP_ARTICLE = _W["prep_article"]
_ARTICLED = frozenset(_W["articled_preps"])
_STOP = re.compile(_W["place_stop"])
_ARTICLE = re.compile(_W["place_article"])
_NOT_PLACE = set(_W["not_place"])
_BARE = re.compile(_W["bare"])
_SET_PLACE = [re.compile(p) for p in _W["set_place"]]
_CITY_ANSWER = [re.compile(p) for p in _W["city_answer"]]
_FOLLOWUP = re.compile(_W["followup"])
_CITY_CANCEL = re.compile(_W["city_cancel"])


def is_weather(t: str) -> bool:
    """True when the normalized sentence asks about the weather."""
    return bool(t) and not _NOT.search(t) and any(rx.search(t) for rx in _ASK)


def when_of(t: str) -> str:
    """The day the sentence names ("" = none: today, with the weather now)."""
    for name in ("day_after", "tomorrow", "weekend"):
        if _WHEN[name].search(t):
            return name
    for i, rx in enumerate(_WEEKDAYS):
        if rx.search(t):
            return str(i)
    for name in ("week", "today", "now"):
        if _WHEN[name].search(t):
            return name
    return ""


def aspect_of(t: str) -> str:
    for name in ("sun", "rain", "wind", "temperature"):
        if _ASPECT[name].search(t):
            return name
    return ""


def _candidate(rest: str) -> str:
    """The start of `rest` that can be the name of a town."""
    m = _STOP.search(rest)
    name = (rest[:m.start()] if m else rest).strip(" ,.;:?!")
    name = _ARTICLE.sub("", name + " ").strip()
    if not name or name in _NOT_PLACE or len(name) < 2 or len(name.split()) > 4:
        return ""
    if any(rx.search(name) for rx in _ASK) or any(rx.search(name) for rx in _ASPECT.values()):
        return ""
    return name if re.fullmatch(r"[a-z][a-z' .\-]*", name) else ""


def place_of(t: str) -> str:
    """The town named in a weather sentence («… in milan tomorrow», «weather
    paris», also after an Italian articled preposition, whose article is put
    back when it is part of the name: see weather.json), "" when it names
    none."""
    for m in _PREP.finditer(t):
        prep = m.group("elided") or " ".join(m.group("prep").split())
        name = _candidate(t[m.end():])
        if name and prep in _ARTICLED and name.split()[0] in _NOT_PLACE:
            continue                       # "in my area", "at the end of the week"
        if name:
            return _PREP_ARTICLE.get(prep, "") + name
    m = _BARE.search(t)
    return _candidate(m.group("place")) if m else ""


def request(t: str) -> dict | None:
    """{"place", "when", "aspect"} for a sentence about the weather (already
    normalized: lowercase, no accents), None for anything else."""
    if not is_weather(t):
        return None
    out = {"when": when_of(t), "aspect": aspect_of(t)}
    place = place_of(t)
    if place:
        out["place"] = place
    return out


def set_place_request(t: str) -> str:
    """The town of «my city is …» / «use … for the weather», else ""."""
    for rx in _SET_PLACE:
        m = rx.match(t)
        if m:
            name = _ARTICLE.sub("", m.group("place").strip(" ,.;:?!") + " ").strip()
            if name and name not in _NOT_PLACE and re.fullmatch(r"[a-z][a-z' ,.\-]*", name):
                return name
    return ""


def city_answer(t: str) -> str | None:
    """What a message says after «For which city?»: the town («milan», «i'm
    in milan»), "" for «never mind» and the like, None when it is neither."""
    t = t.strip(" ,.;:?!")
    if not t or _CITY_CANCEL.fullmatch(t):
        return ""
    for rx in _CITY_ANSWER:
        m = rx.match(t)
        if m:
            name = _ARTICLE.sub("", m.group("place").strip(" ,.;:?!") + " ").strip()
            if (name and name not in _NOT_PLACE and len(name.split()) <= 4
                    and re.fullmatch(r"[a-z][a-z' ,.\-]*", name)):
                return name
    return None


# ------------------------------------------------ the forecast just told
LAST_SECONDS = 600.0
_last: dict = {}


def remember(fc: Forecast) -> None:
    _last.clear()
    _last.update(forecast=fc, time=time.monotonic())


def last(now: float | None = None) -> Forecast | None:
    """The forecast ZETA told a little while ago, for the questions that
    follow it."""
    if not _last or (time.monotonic() if now is None else now) - _last["time"] > LAST_SECONDS:
        return None
    return _last["forecast"]


def is_followup(t: str) -> bool:
    """«so do I need a coat?», «can I go out by bike?» after a forecast."""
    return bool(_FOLLOWUP.search(t))
