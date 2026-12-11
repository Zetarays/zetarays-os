# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities on the user's own text (intelligence/texts.py does
the work; only the local model sees the text):

  rewrite_text       correct, rewrite (formal, casual, shorter, kinder,
                     simpler), summarize or translate the selected text;
                     the result is shown, copied, and pasted over the
                     selection when asked;
  replace_selection  «replace»: the last result goes in place of the
                     selected text;
  read_aloud         «read me this»: the selected text, read aloud;
  draft_text         «write an email to Marco to ...»: a draft in the reply
                     and on the clipboard (an email opens in the mail
                     program: cap_mail.py). Nothing is ever sent.

understand() is the local rule (called by understanding.py on the sentence
as written, before it is split at «and»: a draft is free text).
"""
from __future__ import annotations

import os
import subprocess

from i18n import tr

from .. import texts as T
from .capabilities import capabilities, Outcome

READ_ALOUD = "/usr/libexec/zeta-read-aloud"
REPLY_READ_CHARS = 6000       # read aloud as ZETA's own reply


def _page_pending() -> bool:
    """A web page was just read: «summarize it» is about that page."""
    try:
        from ..sources import webpage
        return webpage.last() is not None
    except Exception:  # noqa: BLE001
        return False


def understand(text: str):
    """[(capability, arguments)] for a request about the user's text, else
    None (also when anything goes wrong: never in the way of other commands)."""
    try:
        req = T.parse(text or "")
    except Exception:  # noqa: BLE001
        return None
    if req is None:
        return None
    if req.action in ("rewrite", "read") and not req.explicit and _page_pending():
        return None
    if req.action == "rewrite":
        args = {"kind": req.kind}
        if req.language:
            args["language"] = req.language
        if req.replace:
            args["replace"] = True
        if req.source:
            args["source"] = req.source
        if req.said_in:
            args["reply_language"] = req.said_in
        return [("rewrite_text", args)]
    if req.action == "read":
        return [("read_aloud", {"source": req.source} if req.source else {})]
    if req.action == "replace":
        return [("replace_selection", {})]
    if req.action == "draft":
        args = {"request": req.text, "kind": req.kind}
        if not req.detail:
            args["vague"] = True
        if req.said_in:
            args["reply_language"] = req.said_in
        return [("draft_text", args)]
    return None


def _no_text() -> Outcome:
    return Outcome(False, tr("I don't see any selected text. Select it first (or copy it), then ask "
                             "me again."), {"log": "no text"})


def _heading(kind: str, language: str) -> str:
    if kind == "correct":
        return tr("Corrected text:")
    if kind == "summarize":
        return tr("Summary:")
    if kind == "translate":
        return tr("Translation into {language}:").format(language=T.language_label(language))
    return tr("Rewritten text:")


def _flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


@capabilities("rewrite_text", "Corrects, rewrites, summarizes or translates the text the user has "
              "selected (or copied), with the local model; the result is copied to the clipboard.",
              {"kind": "correct, improve, formal, casual, shorter, polite, simpler, summarize or translate",
               "language": "for a translation: the target language code (en, it, fr, de, es...)",
               "replace": "true to paste the result over the selected text",
               "source": "clipboard to use the copied text instead of the selection"},
              risk="normal")
def rewrite_text(args):
    kind = (args.get("kind") or "improve").strip().lower()
    if kind not in T.KINDS:
        kind = "improve"
    language = (args.get("language") or "").strip().lower()[:2]
    if kind == "translate" and language not in T.LANGUAGE_NAMES:
        return Outcome(False, tr("Into which language should I translate it?"))
    source = "clipboard" if (args.get("source") or "") == "clipboard" else ""
    text, origin = T.selected_text(source)
    if not text.strip():
        return _no_text()
    window = T.source_window()
    try:
        result = T.work(kind, text, language=language, reply_language=args.get("reply_language") or "")
    except T.TextError as e:
        return Outcome(False, str(e), {"log": "%s: model error" % kind})
    log = "%s of %d characters (%s)" % (kind, len(text), origin)
    if kind == "correct" and not result.cut and T.same_text(result.text, T.tidy(text)):
        return Outcome(True, tr("I found no mistakes in the selected text."),
                       {"log": log + ": no change", "kind": kind, "result": result.text,
                        "cut": False, "origin": origin, "replaceable": False})
    copied = T.copy(result.text)
    T.remember(result.text, window, result.cut)
    lines = [_heading(kind, language), "", result.text, ""]
    if origin == "clipboard" and not source:
        lines.append(tr("(No text was selected: I used the text on the clipboard.)"))
    if result.cut:
        lines.append(tr("(I worked only on the first part of the text: {shown} of {total} characters. "
                        "Select a shorter part for the rest.)").format(shown=result.shown, total=result.total))
    ok = True
    replaceable = not result.cut and bool(window) and not T.is_terminal(window)
    if _flag(args.get("replace")):
        if result.cut:
            lines.append(tr("I didn't put it in place of the selected text: it covers only the first "
                            "part of it."))
        else:
            ok, said = T.paste_over(window, result.text)
            lines.append(said)
            log += ", pasted" if ok else ", not pasted"
            replaceable = replaceable and not ok
    elif copied:
        lines.append(tr("It is on the clipboard: say “replace” to put it in place of the selected text, "
                        "or paste it with Ctrl+V."))
    else:
        lines.append(tr("I couldn't put it on the clipboard."))
    return Outcome(ok, "\n".join(lines).strip(),
                   {"log": log, "kind": kind, "result": result.text, "cut": result.cut,
                    "origin": origin, "replaceable": replaceable})


@capabilities("replace_selection", "Puts the text just corrected, rewritten or translated in place of "
              "the text the user had selected.", {}, risk="normal")
def replace_selection(_args):
    last = T.last()
    if not last:
        return Outcome(False, tr("I have nothing to put in place of the selection yet. First ask me, "
                                 "for example, “correct this” or “make it more formal”."))
    if last.get("cut"):
        return Outcome(False, tr("I worked only on the first part of that text, so I won't put it in "
                                 "place of the whole selection. It is on the clipboard."))
    window = {"address": last.get("address"), "class": last.get("class"), "title": last.get("title")}
    ok, said = T.paste_over(window, last["text"])
    return Outcome(ok, said, {"log": "%d characters %s" % (len(last["text"]), "pasted" if ok else "not pasted")})


@capabilities("read_aloud", "Reads aloud the text the user has selected (or copied).",
              {"source": "clipboard to read the copied text instead of the selection"}, risk="read")
def read_aloud(args):
    source = "clipboard" if (args.get("source") or "") == "clipboard" else ""
    text, origin = T.selected_text(source)
    if not text.strip():
        return _no_text()
    from .. import conversation, speech, reading
    if conversation.running() or speech.enabled():
        # the reply is what ZETA says aloud (the window or the conversation
        # speaks it): starting another voice would talk over it
        body, cut = reading.trim(T.tidy(text), REPLY_READ_CHARS // reading.CHARS_PER_TOKEN)
        if cut:
            body += "\n\n" + tr("(That is only the beginning. To hear all of it, select the text and "
                                "press Super + R.)")
        return Outcome(True, body, {"log": "%d characters (%s)" % (len(text), origin), "spoken": "reply"})
    if not os.access(READ_ALOUD, os.X_OK):
        return Outcome(False, tr("Reading aloud isn't available on this system."))
    try:
        subprocess.Popen([READ_ALOUD] + (["--clipboard"] if origin == "clipboard" else []),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        return Outcome(False, tr("I can't read it aloud: {error}").format(error=e))
    return Outcome(True, tr("I'm reading the selected text aloud. Escape or Super + R stops me."),
                   {"log": "%d characters (%s)" % (len(text), origin), "spoken": "helper"})


@capabilities("draft_text", "Writes a draft (an email, a message, a letter) for the user to copy. "
              "It never sends anything.",
              {"request": "the user's request, as written",
               "kind": "draft, or reply to answer the selected message"}, ["request"], risk="normal")
def draft_text(args):
    request = " ".join((args.get("request") or "").split())
    kind = "reply" if (args.get("kind") or "") == "reply" else "draft"
    if _flag(args.get("vague")):
        return Outcome(False, tr("Who is it for, and what should it say? For example: “write an email to "
                                 "Marco to move the meeting to Thursday”."))
    from . import cap_mail
    if cap_mail.wants(args):     # an email: written with a subject, opened in the mail program (5.0)
        return cap_mail.draft_mail(args)
    message = ""
    if kind == "reply":
        message, _origin = T.selected_text()
        if not message.strip():
            return Outcome(False, tr("Select the message you want to answer (or copy it), then ask me "
                                     "again."))
    try:
        result = T.draft(request, kind, message, reply_language=args.get("reply_language") or "")
    except T.TextError as e:
        return Outcome(False, str(e), {"log": "draft: model error"})
    copied = T.copy(result.text)
    lines = [tr("Here is a draft:"), "", result.text, ""]
    if result.cut:
        lines.append(tr("(I read only the first part of the message you are answering.)"))
    lines.append(tr("It is on the clipboard. I didn't send anything.") if copied
                 else tr("I didn't send anything."))
    return Outcome(True, "\n".join(lines).strip(),
                   {"log": "%s of %d characters" % (kind, len(result.text)), "result": result.text})
