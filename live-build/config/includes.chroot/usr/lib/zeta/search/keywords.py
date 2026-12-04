# SPDX-License-Identifier: GPL-3.0-or-later
"""Words that lead to an action or a Settings page, shared by zeta-search
(Super + S) and the search field of the Settings sidebar: one table, so
the two searches find the same things.

The words (Italian and English) are language data in
/usr/share/zeta/i18n-data/zeta-search.json (see i18n_data.py). No GTK here.
"""
import unicodedata

from i18n_data import load

KEYWORDS = load("zeta-search")["keywords"]

# Settings page (zeta-settings key) -> entry of KEYWORDS
PAGE_KEYWORDS = {"appearance": "appearance", "dock": "dock", "network": "network",
                 "audio": "sound", "ai": "ai", "security": "security", "firewall": "security",
                 "lock-screen": "lock", "power": "power", "windows": "windows",
                 "desktop": "desktop"}


def page_words(key):
    """The search words of a Settings page ("" when it has none)."""
    return KEYWORDS.get(PAGE_KEYWORDS.get(key, ""), "")


def fold(text):
    """Lower case, without accents: "Café" and "cafe" match."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def matches(query, *texts):
    """True when every word of the query appears in one of the texts."""
    words = fold(query).split()
    if not words:
        return True
    hay = " ".join(fold(t) for t in texts)
    return all(w in hay for w in words)
