# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core: the mail Thunderbird downloaded, read on this computer
(intelligence/inbox.py does the reading; nothing is sent anywhere).

  check_mail   «do I have new emails?», «read my email», «who wrote to
               me?»: the unread messages (or the latest ones), sender,
               subject and when.
  read_mail    «read Marco's email», «what did Anna write to me?», «read the
               last email»: one message, its text without the quoted
               history. It is kept for a few minutes: «reply that ...» then
               writes the answer (agent/cap_mail.py, draft_mail, which opens
               it in Thunderbird and never sends).
  ask_reply    a bare «reply» after a message was read: asks what to
               answer; for two minutes «tell him that ...» is that answer.

Words: i18n-data/inbox.json. Guest mode: refused (the owner's mail).
"""
from __future__ import annotations

import re
import time

from i18n import ntr, tr
from i18n_data import load

from .. import guest
from .. import inbox as I
from .. import maildraft as M
from .capabilities import Outcome, capabilities
from .state import fold

_W = load("inbox")
_CHECK = re.compile(_W["check"])
_READ = re.compile(_W["read"])
_REPLY = re.compile(_W["reply"])
_REPLY_BARE = re.compile(_W["reply_bare"])
_REPLY_ANSWER = re.compile(_W["reply_answer"])
BODY_CHARS = 1500
ASK_SECONDS = 120                 # how long «tell him that ...» answers the question of ask_reply
_asked = [0.0]


def _norm(text):
    t = fold((text or "").replace("’", "'"))
    return " ".join(t.split()).strip(" .,:;!?")


def understand(text: str):
    """[(capability, arguments)] for a mail-reading request, else None."""
    t = _norm(text)
    if not t:
        return None
    if _CHECK.fullmatch(t):
        return [("check_mail", {})]
    m = _READ.fullmatch(t)
    if m:
        who = next((g for g in m.groups() if g), "") or ""
        if re.fullmatch(_W["pronouns"], who):
            return None
        return [("read_mail", {"sender": who})]
    if I.last_read() is not None and _REPLY_BARE.fullmatch(t):
        return [("ask_reply", {})]
    if I.last_read() is not None and (_REPLY.fullmatch(t) or (
            time.time() - _asked[0] <= ASK_SECONDS and _REPLY_ANSWER.fullmatch(t))):
        return [("draft_mail", {"request": " ".join((text or "").split()), "kind": "reply",
                                "from_inbox": True})]
    return None


def _no_mail_reason():
    profile = M.profile_dir()
    if not profile:
        return tr("Thunderbird has never been opened on this computer: open Mail, add your account, "
                  "then ask me again.")
    if not M.has_account(profile):
        return tr("Thunderbird has no email account yet: set one up there, then ask me again.")
    if not I.mailboxes(profile):
        return tr("I don't find mail downloaded by Thunderbird yet: open Mail once so it downloads it, "
                  "then ask me again.")
    return ""


def _guest(_args):
    if guest.active():
        return Outcome(False, guest.refusal())
    return None


def _line(m):
    when = I.when(m.date)
    subject = m.subject or tr("(no subject)")
    return "• %s: %s%s" % (m.name or m.address, subject, ("  (" + when + ")") if when else "")


@capabilities("check_mail", "Tells which emails arrived (unread first): sender, subject, when. Reads the mail "
              "Thunderbird downloaded, on this computer.", risk="read", check=_guest)
def check_mail(args):
    mails = I.recent(60)
    if not mails:
        why = _no_mail_reason()
        return Outcome(not why, why or tr("Your inbox is empty."), {"form": "text"})
    unread = [m for m in mails if m.unread]
    if unread:
        shown = unread[:6]
        head = ntr("You have {n} unread email:", "You have {n} unread emails:", len(unread)).format(n=len(unread))
    else:
        shown = mails[:4]
        head = tr("No unread email. The latest ones:")
    lines = [head] + [_line(m) for m in shown]
    if len(unread) > len(shown):
        lines.append(tr("…and {n} more.").format(n=len(unread) - len(shown)))
    who = shown[0].name.split()[0] if shown[0].name else shown[0].address
    lines.append(tr("Say “read the email from {name}” to hear one.").format(name=who))
    return Outcome(True, "\n".join(lines), {"form": "text", "log": "check mail: %d unread" % len(unread)})


@capabilities("ask_reply", "Asks what to answer to the email just read.", risk="read", check=_guest)
def ask_reply(args):
    mail = I.last_read()
    if mail is None:
        return Outcome(False, tr("Which email? Ask me to read it first, then say “reply that …”."))
    _asked[0] = time.time()
    who = (mail.name or mail.address or "").split()[0] if (mail.name or mail.address) else ""
    return Outcome(True, tr("What should I answer {name}? Say, for example: “reply that Thursday is fine”.").format(
        name=who), {"form": "text"})


@capabilities("read_mail", "Reads one email aloud: the latest, or the latest from someone (a name or part of the "
              "address). Then 'reply that ...' writes the answer.", {"sender": "who sent it (optional)"},
              risk="read", check=_guest)
def read_mail(args):
    mails = I.recent(200)
    if not mails:
        why = _no_mail_reason()
        return Outcome(False, why or tr("Your inbox is empty."))
    who = (args.get("sender") or "").strip()
    if who and not re.fullmatch(r"(?i)" + _W["last_words"], who):
        mail = I.find(who, mails)
        if mail is None:
            return Outcome(False, tr("I don't find emails from {name} among the latest ones.").format(name=who))
    else:
        mail = mails[0]
    I.remember(mail)
    body = mail.body or tr("(no text: maybe only attachments or images)")
    if len(body) > BODY_CHARS:
        body = body[:BODY_CHARS].rsplit(" ", 1)[0] + " …"
    when = I.when(mail.date)
    lines = [tr("From: {sender}").format(sender=mail.sender),
             tr("Subject: {subject}").format(subject=mail.subject or tr("(no subject)"))]
    if when:
        lines.append(tr("Received: {when}").format(when=when))
    lines += ["", body, "", tr("To answer, say “reply that …”: I'll write the draft, you send it.")]
    return Outcome(True, "\n".join(lines), {"form": "text", "log": "read mail"})
