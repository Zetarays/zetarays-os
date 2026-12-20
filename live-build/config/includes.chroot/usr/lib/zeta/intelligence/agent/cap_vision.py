# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capability «look» (5.0, intelligence/vision.py does the work):

  look_at_screen(question, target, path)   read: the local model that sees
        looks at the window in front, the whole screen, an image file or the
        image on the clipboard and answers the question; without that
        optional model, the text recognized on the window is the answer,
        with a note on how to add the model. Target "area" (6.0): the user
        drags over a part of the screen, its text is read first
        (vision.answer_area).

The usual requests («what's on the screen?», «describe this image», «what
does this error say?») are recognized before the action chooser and get a
streamed answer (vision.respond); this action is for the other phrasings the
model maps to it, and for a turn without the conversation (the reply comes
whole). The picture never leaves the computer and is never stored; the
action log keeps only the target.
"""
from __future__ import annotations

import os

from i18n import tr

from .. import vision as V
from .capabilities import capabilities, Outcome

TARGETS = ("screen", "window", "image", "error", "area")
EXCERPT_CHARS = 1500


def request_for(args) -> V.Request:
    """The vision request of the action's arguments (an unknown target is
    the window in front; a path makes it an image)."""
    target = str(args.get("target") or "").strip().lower()
    path = str(args.get("path") or "").strip().strip("«»\"'“”")
    if path:
        return V.Request("image", path=os.path.expanduser(path))
    return V.Request(target if target in TARGETS else "window")


def text_answer(req: V.Request) -> Outcome:
    """Without the model that sees: the text on the window (or in the
    image), as read by tesseract, and the note."""
    from .. import reading
    try:
        if req.kind == "image":
            raw, name = V.picture(req)
            doc = reading.Document("screen", name, reading.clean(V._ocr_bytes(raw)))
        else:
            doc = reading.screen_text()
    except (reading.ReadError, V.SeeError) as e:
        return Outcome(False, "%s\n\n%s" % (e, V.no_model_note()))
    if not reading.has_words(doc.text):
        return Outcome(False, tr("I found no text in {source}, and I can't see pictures yet.").format(
            source="“%s”" % doc.source) + "\n\n" + V.no_model_note())
    body = doc.text[:EXCERPT_CHARS].rstrip() + ("…" if len(doc.text) > EXCERPT_CHARS else "")
    return Outcome(True, tr("This is the text I read in {source}:").format(source="“%s”" % doc.source)
                   + "\n" + body + "\n\n" + V.no_model_note())


@capabilities("look_at_screen",
              "Looks at the user's screen, the window in front, or an image, and answers a question "
              "about what is shown (describe it, explain a window, read an error).",
              {"question": "the user's request, as they said it",
               "target": "what to look at: screen, window (default), image, error, or area (a part of "
                         "the screen the user selects)",
               "path": "an image file the user named, if any"}, risk="read")
def look_at_screen(args):
    req = request_for(args)
    question = " ".join(str(args.get("question") or "").split()) or tr("Describe what you see.")
    log = {"log": "look_at_screen(%s)" % req.kind}
    if req.kind == "area":
        result = V.answer_area(question)
        return Outcome(not result["error"], result["text"], dict(log, model=result["model"]))
    if not V.vision_model():
        out = text_answer(req)
        out.data.update(log)
        return out
    from ..registry import Registry
    result = V.look(question, req, Registry().resolve_default())
    return Outcome(not result["error"], result["text"], dict(log, model=result["model"]))
