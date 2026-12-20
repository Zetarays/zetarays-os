# SPDX-License-Identifier: GPL-3.0-or-later
"""Exchange rates: the euro reference rates of the European Central Bank
(6.0), the one fetcher every ZETA answer about currencies uses.

The ECB publishes one small XML file per working day, around 16:00 CET
(https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml): about 30
currencies against the euro, with the date they refer to. It is public, it
needs no key, and the request carries nothing about the user: no question,
no amount, no currency asked about. It goes through sources/net.py (public
addresses only, the project's User-Agent, a size and a time limit, the
"looking online" indicator of websearch.network()) and only when the
web_lookup switch is on; the caller checks the switch (sources.online()),
as for the weather.

The rates are kept for a day in ~/.cache/zeta/rates.json (0600); without a
network an older copy, up to a week old, is still used and said to be old.
Every answer cites the date of the rates.

    get()                          -> Rates (raises RatesError)
    convert(amount, "USD", "JPY", rates)
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from i18n import tr

from ..providers.base import CancelToken, Canceled
from . import net

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
TIMEOUT = 6.0
MAX_BYTES = 64 * 1024
TTL = 24 * 3600                       # one day at most
PUBLISHED = (16, 15)                  # the ECB publishes the day's rates around 16:00, Frankfurt time
STALE_OK = 7 * 24 * 3600              # offline: an older copy, said to be old
CACHE_FILE = os.path.expanduser("~/.cache/zeta/rates.json")
RETRY_AFTER = 60.0                    # after a failed request the ECB is left alone this long
_DAY = re.compile(r"<Cube\s+time=['\"](\d{4})-(\d{2})-(\d{2})['\"]")
_RATE = re.compile(r"<Cube\s+currency=['\"]([A-Z]{3})['\"]\s+rate=['\"]([0-9]+(?:\.[0-9]+)?)['\"]")
_memory: dict = {}
_failed: dict = {"at": None, "reason": ""}  # the last failed request (time.monotonic())


class RatesError(Exception):
    """Why there are no rates to tell, in the user's language."""


@dataclass(frozen=True)
class Rates:
    day: date                         # the day the rates refer to
    per_euro: dict                    # "USD" -> 1.17 (EUR -> 1.0 included)
    fetched: float                    # when they were downloaded (epoch)
    stale: bool = False               # an older copy: the ECB could not be reached


def service() -> str:
    """The source as it is credited."""
    return tr("European Central Bank")


def parse(body: bytes) -> tuple:
    """(day, {currency: units per euro}) of the ECB daily file. Read with
    two patterns, never as XML with entities: it is data from the network.
    Raises ValueError when the file is not the expected one."""
    text = body.decode("utf-8", "replace")
    m = _DAY.search(text)
    if not m:
        raise ValueError("no date")
    day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    per_euro = {"EUR": 1.0}
    for code, value in _RATE.findall(text):
        rate = float(value)
        if rate > 0:
            per_euro[code] = rate
    if len(per_euro) < 5 or "USD" not in per_euro:
        raise ValueError("too few rates")
    return day, per_euro


def _disk(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        day = date.fromisoformat(data["day"])
        per_euro = {str(k): float(v) for k, v in data["per_euro"].items() if float(v) > 0}
        return Rates(day, per_euro, float(data["fetched"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _store(rates: Rates, path: str) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from system import atomic_file
        with atomic_file(path, 0o600) as f:
            json.dump({"day": rates.day.isoformat(), "per_euro": rates.per_euro,
                       "fetched": rates.fetched}, f)
    except OSError:
        pass                          # the cache is a convenience


def _cached(path: str):
    return _memory.get(path) or _disk(path)


def get(token: CancelToken | None = None, cache_file: str | None = None, now: float | None = None) -> Rates:
    """Today's reference rates: from the cache when they are less than a
    day old, else downloaded once. Raises RatesError (and Canceled)."""
    path = cache_file or CACHE_FILE
    now = time.time() if now is None else now
    old = _cached(path)
    if old is not None and 0 <= now - old.fetched < TTL and now < next_publication(old.fetched):
        return old
    if _failed["at"] is not None and time.monotonic() - _failed["at"] < RETRY_AFTER:
        return _stale_or_fail(old, now, _failed["reason"])
    try:
        got = net.fetch(URL, accept="application/xml, text/xml", types=("text/xml", "application/xml", "+xml"),
                        max_bytes=MAX_BYTES, timeout=TIMEOUT, token=token)
        day, per_euro = parse(got.body)
    except Canceled:
        raise
    except (net.FetchError, ValueError) as e:
        reason = str(e) if isinstance(e, net.FetchError) else \
            tr("{site} sent a reply I can't read.").format(site=service())
        _failed.update(at=time.monotonic(), reason=reason)
        return _stale_or_fail(old, now, reason)
    _failed["at"] = None
    rates = Rates(day, per_euro, now)
    _memory[path] = rates
    _store(rates, path)
    return rates


def next_publication(after: float) -> float:
    """The first time after `after` (epoch seconds) when the ECB may have
    published new rates: 16:15 in Frankfurt, every day (on a day without
    rates the same ones come back, once). A copy is kept until then, not a
    whole day from when it was fetched."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo("Europe/Berlin")
    then = datetime.fromtimestamp(after, zone)
    due = then.replace(hour=PUBLISHED[0], minute=PUBLISHED[1], second=0, microsecond=0)
    if due <= then:
        due = (due + timedelta(days=1)).replace(hour=PUBLISHED[0], minute=PUBLISHED[1])
    return due.timestamp()


def _stale_or_fail(old, now: float, reason: str) -> Rates:
    if old is not None and 0 <= now - old.fetched < STALE_OK:
        return Rates(old.day, old.per_euro, old.fetched, True)
    raise RatesError(reason)


def rate(source: str, target: str, rates: Rates) -> float | None:
    """How many `target` one `source` buys (through the euro), None when
    the ECB does not publish one of them."""
    a, b = rates.per_euro.get(source), rates.per_euro.get(target)
    if not a or not b:
        return None
    return b / a


def convert(amount: float, source: str, target: str, rates: Rates) -> float | None:
    r = rate(source, target, rates)
    return None if r is None else amount * r
