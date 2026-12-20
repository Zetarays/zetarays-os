# SPDX-License-Identifier: GPL-3.0-or-later
"""How searched words are compared, for the light programs (Search, Photos):
only unicodedata is imported, nothing else. The Settings sidebar search
(search/keywords.py) uses it too.

ZETA's requests use the other rule, intelligence/agent/state.py fold (lower(),
NFD): its replies depend on it, so the two are kept apart.
"""
import unicodedata


def fold(text) -> str:
    """Lower case (casefold: "ß" -> "ss"), no accents, compatibility forms
    as plain letters (NFKD: "ﬁ" -> "fi"), one kind of apostrophe."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))
