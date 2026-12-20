# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: sunrise and sunset, worked out on this computer (6.0).

«When does the sun set?», «sunrise in Oslo on June 21», «sunrise tomorrow»: the
times come from the position of the sun, computed here with the NOAA solar
calculator equations (Meeus, "Astronomical Algorithms"; accurate to about a
minute between the polar circles). Nothing is sent: the saved town has its
coordinates and time zone already. A town named in the question is found by
name with the place-name service (places.py), and only when looking online
is on.

The weather capability hands every question about sunrise or sunset here
(agent/cap_knowledge.py), so the forecast is not needed for them and a day
far from today («on June 21») is told for that day, not for today.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from i18n import tr

from ..agent.state import norm_request
from . import places, weather

ZENITH = 90.833        # degrees: refraction and the sun's radius, as NOAA uses
DAYS_MAX = 7           # at most a week of times in one answer
YEAR_MIN, YEAR_MAX = 4, 9996   # leap years: a February 29 keeps its date


@dataclass
class SunDay:
    day: date
    sunrise: datetime | None = None      # local to the place
    sunset: datetime | None = None
    polar: str = ""                      # "", "night" (no sunrise) or "day" (no sunset)

    @property
    def daylight(self) -> timedelta:
        if self.polar == "day":
            return timedelta(hours=24)
        if self.polar == "night" or self.sunrise is None or self.sunset is None:
            return timedelta(0)
        return self.sunset - self.sunrise


# ------------------------------------------------------------- the equations
def _julian_century(day: date, minutes_utc: float) -> float:
    jd = day.toordinal() + 1721424.5 + minutes_utc / 1440.0
    return (jd - 2451545.0) / 36525.0


def _sun(t: float) -> tuple[float, float]:
    """(declination in degrees, equation of time in minutes) at Julian
    century t."""
    mean_long = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    ecc = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    m = math.radians(anomaly)
    center = (math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
              + math.sin(2 * m) * (0.019993 - 0.000101 * t) + math.sin(3 * m) * 0.000289)
    omega = math.radians(125.04 - 1934.136 * t)
    apparent = math.radians(mean_long + center - 0.00569 - 0.00478 * math.sin(omega))
    obliquity = (23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
                 + 0.00256 * math.cos(omega))
    eps = math.radians(obliquity)
    declination = math.degrees(math.asin(math.sin(eps) * math.sin(apparent)))
    y = math.tan(eps / 2) ** 2
    l0 = math.radians(mean_long)
    eq_time = 4 * math.degrees(y * math.sin(2 * l0) - 2 * ecc * math.sin(m)
                               + 4 * ecc * y * math.sin(m) * math.cos(2 * l0)
                               - 0.5 * y * y * math.sin(4 * l0) - 1.25 * ecc * ecc * math.sin(2 * m))
    return declination, eq_time


def _event(day: date, lat: float, lon: float, rising: bool):
    """Minutes after midnight UTC of the sunrise (rising) or the sunset of
    `day`, or "night" / "day" when the sun does not cross the horizon.
    Two passes: the sun's position is taken again at the time found."""
    minutes = 720.0 - 4 * lon                     # solar noon, roughly
    for _pass in range(2):
        declination, eq_time = _sun(_julian_century(day, minutes))
        phi, delta = math.radians(lat), math.radians(declination)
        cos_h = (math.cos(math.radians(ZENITH)) / (math.cos(phi) * math.cos(delta))
                 - math.tan(phi) * math.tan(delta))
        if cos_h > 1:
            return "night"
        if cos_h < -1:
            return "day"
        hour_angle = math.degrees(math.acos(cos_h))
        minutes = 720 - 4 * (lon + (hour_angle if rising else -hour_angle)) - eq_time
    return minutes


def times(day: date, lat: float, lon: float, zone) -> SunDay:
    """Sunrise and sunset of `day` (a date at the place) in the time zone
    `zone` (a tzinfo)."""
    out = SunDay(day)
    # the first and last years of the calendar overflow once shifted by the
    # time zone: worked out on a leap year inside it (the sun's times repeat
    # from year to year within a minute or two)
    day = day.replace(year=min(max(day.year, YEAR_MIN), YEAR_MAX))
    midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    for rising in (True, False):
        event = _event(day, lat, lon, rising)
        if isinstance(event, str):
            out.polar = event
            out.sunrise = out.sunset = None
            return out
        when = (midnight + timedelta(minutes=event)).astimezone(zone)
        if rising:
            out.sunrise = when
        else:
            out.sunset = when
    return out


def zone_of(place: places.Place):
    """The time zone of the place (from the place-name service), else the
    computer's own."""
    if place.timezone:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(place.timezone)
        except Exception:  # noqa: BLE001 - unknown zone name: the local one
            pass
    return datetime.now().astimezone().tzinfo


# ------------------------------------------------------- what was asked
_ISO_DAY = re.compile(r"\b(\d{4})-(\d\d)-(\d\d)\b")


def _named_day(t: str, now: datetime) -> tuple[date | None, str]:
    """(the day the sentence names: «june 21», «21/6», «2027-03-01»,
    the sentence without it)."""
    m = _ISO_DAY.search(t)
    if m:
        rest = (t[:m.start()] + t[m.end():]).strip()
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), rest
        except ValueError:
            return None, rest
    from .. import timeparse
    found = timeparse.parse(t, now)
    return found.named_day, " ".join(found.rest.split())


def request(t: str, now: datetime | None = None) -> dict | None:
    """{"aspect": "sun", "when", "place"?} for a normalized sentence about
    sunrise or sunset, None for anything else. "when" is what the weather
    understands («tomorrow», «weekend», a weekday) or the ISO date the
    sentence names («on June 21»)."""
    if weather.aspect_of(t) != "sun":
        return None
    asked = weather.request(t)
    day, rest = _named_day(t, now or datetime.now())
    if asked is None:
        # not a weather sentence: «sunrise on June 21» (a day named) or a
        # sentence that starts with the word («alba a Milano»), never a
        # command («remind me at sunset») or a question about the word
        if weather._NOT.search(t) or (day is None and not weather._ASPECT["sun"].match(t)):
            return None
        asked = {"when": weather.when_of(t)}
    if not asked.get("place"):
        place = weather.place_of(rest)
        if place:
            asked["place"] = place
    asked["aspect"] = "sun"
    if day is not None and asked.get("when", "") in ("", "now", "today"):
        asked["when"] = day.isoformat()
    return asked


def days_for(when: str, today: date) -> list:
    """The days `when` stands for: an ISO date, or what weather.pick_days
    understands."""
    try:
        return [date.fromisoformat(when)]
    except ValueError:
        pass
    if when == "week":
        return [today + timedelta(days=i) for i in range(DAYS_MAX)]
    if when == "weekend":
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        return [today] if today.weekday() == 6 else [saturday, saturday + timedelta(days=1)]
    if when == "tomorrow":
        return [today + timedelta(days=1)]
    if when == "day_after":
        return [today + timedelta(days=2)]
    if when in ("0", "1", "2", "3", "4", "5", "6"):
        return [today + timedelta(days=(int(when) - today.weekday()) % 7)]
    return [today]


# ------------------------------------------------------------ the answer
def _hours(span: timedelta) -> str:
    minutes = int(round(span.total_seconds() / 60))
    return tr("{hours} h {minutes} min").format(hours=minutes // 60, minutes=minutes % 60)


def _clock(when: datetime, u: weather.Units) -> str:
    return weather.clock(when.strftime("%H:%M"), u)


def line(sd: SunDay, place: str, today: date, u: weather.Units) -> str:
    """«Today in Milan: sunrise at 07:43, sunset at 16:42 (8 h 59 min of
    daylight).»"""
    from ..timeparse import describe_day
    now = datetime(today.year, today.month, today.day)
    head = tr("{day} in {place}").format(day=describe_day(sd.day, now), place=place)
    head = head[:1].upper() + head[1:]
    if sd.polar == "night":
        return tr("{head}: the sun does not rise (polar night).").format(head=head)
    if sd.polar == "day":
        return tr("{head}: the sun does not set (midnight sun).").format(head=head)
    return tr("{head}: sunrise at {sunrise}, sunset at {sunset} ({daylight} of daylight).").format(
        head=head, sunrise=_clock(sd.sunrise, u), sunset=_clock(sd.sunset, u), daylight=_hours(sd.daylight))


def compose(place: places.Place, when: str, today: date | None = None, u: weather.Units | None = None) -> str:
    """The answer for the days `when` names, at `place`."""
    zone = zone_of(place)
    today = today or datetime.now(zone).date()
    u = u or weather.units()
    lines = [line(times(d, place.latitude, place.longitude, zone), place.name, today, u)
             for d in days_for(when, today)[:DAYS_MAX]]
    lines.append(tr("(Worked out on this computer from the position of the sun.)"))
    return "\n".join(lines)


def answer(args: dict, online: bool, lang: str = "en") -> tuple[bool, str]:
    """(done, text) for the weather capability asked about the sun: the
    place named (found online), else the saved one; none: «For which
    city?», asked once, like the weather."""
    when = str(args.get("when") or "")
    asked = str(args.get("place") or "").strip()
    place = places.load()
    if asked and not (place is not None and norm_request(asked) == norm_request(place.name)):
        if not online:
            return False, tr("To find “{name}” I need to look online, which is turned off. I can tell the "
                             "times for your own town, or you can turn it on in Settings › AI.").format(name=asked)
        try:
            place = places.geocode(asked, lang)[0]
        except places.PlaceError as e:
            return False, str(e)
        if args.get("save"):                   # the answer to «For which city?»
            try:
                places.save(place)
            except OSError:
                pass                           # told for this time all the same
    if place is None:
        places.ask_city(when, "sun")
        return True, tr("For which city? Tell me the town once and I'll remember it.")
    return True, compose(place, when)
