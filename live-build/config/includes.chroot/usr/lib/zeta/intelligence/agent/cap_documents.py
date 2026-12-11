# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities on the content of the user's files
(intelligence/documents.py does the work; only the content index of the
search panel is read):

  find_in_files   the files that contain some words, with the sentence;
  ask_documents   a question answered from the files, with file and page;
  open_found      «open the second one», «open it»: one of the files of
                  the list just shown.
"""
from __future__ import annotations

import os

from i18n import ntr, tr

from .. import documents as D
from .capabilities import capabilities, Outcome


def _where(name: str, page: int, path: str) -> str:
    """«quote.pdf, page 2 (~/Documents/Home)»."""
    return "%s%s (%s)" % (name, ", " + tr("page {n}").format(n=page) if page else "",
                          D.short_path(os.path.dirname(path)))


def _log_line(n, files) -> str:
    """The action log line of a search or a question inside files: how many
    files and their names, never the sentences found in them."""
    names = []
    for f in files:
        p = f.get("path") if isinstance(f, dict) else f
        if p:
            names.append(os.path.basename(str(p)))
    return "%d file(s): %s" % (n, ", ".join(names[:5]))


@capabilities("find_in_files", "Searches for words inside the user's files (their text, not their names).",
              {"text": "the words to look for inside the files"}, ["text"], risk="read")
def find_in_files(args):
    text = (args.get("text") or "").strip().strip("«»\"'“”")
    if not text:
        return Outcome(False, tr("What should I search for?"))
    count, building = D.index_state()
    if not count:
        return Outcome(False, D.no_index_message(), {"found": [], "files": []})
    hits = D.find(text)
    if not hits:
        if building:
            message = tr("No file I have read so far contains “{text}”. I'm still reading the "
                         "others: the search panel (Super + S) shows how far I am.").format(text=text)
        else:
            message = tr("No file contains “{text}”.").format(text=text)
        return Outcome(True, message, {"found": [], "files": []})
    files = [{"path": h.path, "name": h.name, "page": h.page, "sentence": h.sentence} for h in hits]
    D.remember_found(files)
    lines = [ntr("Found in {n} file:", "Found in {n} files:", len(hits)).format(n=len(hits))]
    for i, h in enumerate(hits, 1):
        lines.append("%d. %s" % (i, _where(h.name, h.page, h.path)))
        if h.sentence:
            lines.append("   «%s»" % h.sentence)
    if len(hits) == 1:
        lines.append(tr("To open it, say “open it”."))
    else:
        lines.append(tr("To open one, say for example “open the second one”."))
    return Outcome(True, "\n".join(lines), {"found": [h.path for h in hits], "files": files,
                                             "log": _log_line(len(hits), [h.path for h in hits])})


@capabilities("ask_documents", "Answers a question from the text of the user's own files, "
              "with the file and the page it comes from.",
              {"question": "the question, as the user asked it"}, risk="read")
def ask_documents(args):
    question = " ".join((args.get("question") or args.get("text") or "").split())
    if not question:
        return Outcome(False, tr("What do you want to know from your documents?"))
    result = D.answer(question, D.model_asker())
    return Outcome(result.ok, result.text, {"files": result.files, "state": result.state,
                                            "log": _log_line(len(result.files or []), result.files or [])})


@capabilities("open_found", "Opens one of the files of the list just shown by a search inside files.",
              {"number": "its place in the list: 1 is the first (default), -1 the last"})
def open_found(args):
    files = D.last_found()
    if not files:
        return Outcome(False, tr("I have no list of found files right now. Search first, for "
                                 "example: “find the file where it says invoice”."))
    try:
        n = int(args.get("number") or 1)
    except (TypeError, ValueError):
        n = 1
    if n == -1:
        n = len(files)
    if not 1 <= n <= len(files):
        return Outcome(False, ntr("There is only {n} file in the list.",
                                  "There are only {n} files in the list.", len(files)).format(n=len(files)))
    path = files[n - 1]["path"]
    if not os.path.isfile(path):
        return Outcome(False, tr("“{name}” is no longer where I found it.").format(
            name=os.path.basename(path)))
    from . import capabilities as C
    return C.open_file({"item": path})
