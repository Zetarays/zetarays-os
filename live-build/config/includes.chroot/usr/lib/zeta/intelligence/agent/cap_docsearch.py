# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: «where did I put the insurance letter?».

  find_document(text)   looks for the file both ways at once and shows the
                        two groups: files whose NAME has the words
                        (search_files, as «find ...» does) and files whose
                        TEXT has them (find_in_files: the content index of
                        the search panel). One numbered list, so «open the
                        second one» works on either group.

A bare question ("where did I save the quote?") used to reach the model,
which cannot see the disk. In guest mode the owner's files are not
searched. Words: i18n-data/docsearch.json.
"""
from __future__ import annotations

import os
import re

from i18n import tr
from i18n_data import load

from .. import guest
from . import capabilities as C
from . import state as S
from .capabilities import Outcome, capabilities

_W = load("docsearch")
_WHERE = [re.compile(p) for p in _W["where"]]
_NOISE = set(_W["noise"])
MAX_WORDS = 4
NAME_RESULTS = 8


def understand(t: str):
    """("find_document", {"text": ...}) for these sentences; None otherwise.
    `t` as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    for rx in _WHERE:
        m = rx.fullmatch(t)
        if m:
            q = m.group("q").strip(" ?.,«»\"'“”")
            if keywords(q):
                return "find_document", {"text": q}
    return None


def keywords(text: str) -> list[str]:
    """The words that name the file: no articles, no «file» or «document»."""
    out = []
    for w in re.findall(r"[\w][\w.\-]*", S.norm(text or "")):
        w = w.strip(".-_")
        if w and w not in _NOISE and (len(w) > 2 or w.isdigit()) and w not in out:
            out.append(w)
    return out[:MAX_WORDS]


def by_name(words: list[str]) -> list[str]:
    """Files whose name holds the words: all of them first, then most of
    them (search_files once per word; folders are left out, «open the
    second one» opens files)."""
    if not words:
        return []
    found = {}
    for w in words:
        es = C.search_files({"text": w})
        for p in (es.data or {}).get("found") or []:
            if os.path.isfile(p):
                found.setdefault(p, 0)
    scored = []
    for p in found:
        name = S.norm(os.path.basename(p.rstrip("/")))
        n = sum(1 for w in words if w in name)
        if n:
            scored.append((-n, len(p), p))
    if not scored:
        return []
    best = -min(s[0] for s in scored)
    need = len(words) if best == len(words) else best
    return [p for n, _l, p in sorted(scored) if -n >= need][:NAME_RESULTS]


def _check(args):
    if guest.active():
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


@capabilities("find_document", "Finds a document the user saved somewhere («where did I put the insurance "
                                "letter?»): files whose name has the words and files whose text has them.",
              {"text": "the words that describe the file"}, ["text"], risk="read", check=_check)
def find_document(args):
    stop = _check(args)
    if stop:
        return stop
    text = " ".join(str(args.get("text") or "").split()).strip(" ?.,«»\"'“”")
    words = keywords(text)
    if not words:
        return Outcome(False, tr("Which document? Tell me a word of its name or of its text."))
    from .. import documents as D
    names = by_name(words)
    count, _building = D.index_state()
    inside = []
    if count:
        seen = set(names)
        inside = [h for h in D.find(" ".join(words)) if h.path not in seen]
    lines, files = [], []
    if names:
        lines.append(tr("By name:"))
        for p in names:
            files.append({"path": p, "name": os.path.basename(p.rstrip("/")), "page": 0})
            lines.append("%d. %s" % (len(files), C._short(p)))
    if inside:
        lines.append(tr("Inside the files:"))
        for h in inside:
            files.append({"path": h.path, "name": h.name, "page": h.page})
            where = C._short(h.path) + (", " + tr("page {n}").format(n=h.page) if h.page else "")
            lines.append("%d. %s" % (len(files), where))
            if h.sentence:
                lines.append("   «%s»" % h.sentence)
    log = "%d by name, %d inside" % (len(names), len(inside))
    if not files:
        message = tr("I found no file called or mentioning “{text}”.").format(text=text)
        if not count:
            message += " " + D.no_index_message()
        return Outcome(True, message, {"found": [], "log": log})
    D.remember_found(files)
    if len(files) == 1:
        lines.append(tr("To open it, say “open it”."))
    else:
        lines.append(tr("To open one, say for example “open the second one”."))
    if not count:
        lines.append(D.no_index_message())
    return Outcome(True, "\n".join(lines), {"found": [f["path"] for f in files], "log": log})
