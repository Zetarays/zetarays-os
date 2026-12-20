# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: one request to a public service without a key (6.0).

The rules every web_lookup source follows, in one place: the request runs
inside websearch.network(site) (the screen shows where ZETA is looking),
with the project's User-Agent, a 5-second limit and a size limit, and no
retry after the service said "later": a 429 or 503 with Retry-After leaves
that service alone for as long as it asked (a missing or unreadable value:
one minute). The Wikimedia sites (Wikidata, Wiktionary) go through
websearch._wiki_json instead, which keeps the same rules with one budget
shared with Wikipedia.
"""
from __future__ import annotations

import urllib.error

from .. import websearch
from ..providers.base import CancelToken, get_json

TIMEOUT = websearch.TIMEOUT
MAX_BYTES = 256 * 1024


def paused(site: str) -> float:
    """Seconds `site` still asked to be left alone (0: it can be asked)."""
    return websearch.PAUSES.left(site)


def get(site: str, url: str, token: CancelToken | None = None, max_bytes: int = MAX_BYTES):
    """The JSON reply of `url`. Raises OSError (also for "asked to wait"),
    ValueError (too large, not JSON) or Canceled."""
    if paused(site) > 0:
        raise OSError("%s asked to wait" % site)
    try:
        with websearch.network(site):
            return get_json(url, websearch.JSON_HEADERS, timeout=TIMEOUT, max_bytes=max_bytes, token=token, retries=0)
    except urllib.error.HTTPError as e:
        websearch.PAUSES.note(site, e)
        raise


def wikimedia(site: str, url: str, token: CancelToken | None = None, max_bytes: int = MAX_BYTES):
    """The JSON reply of a Wikimedia API (wikidata.org, *.wiktionary.org)."""
    return websearch._wiki_json(url, token, max_bytes, site=site)
