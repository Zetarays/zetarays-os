# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core: emails written by the local model and opened in the mail
program (intelligence/maildraft.py does the work). ZETA never sends: the
user reads the draft and presses Send.

  draft_mail   «write an email to Marco to say ...», «send an email to ...»,
               «reply to this email ...» (the selected message): subject and
               message in the compose window of the mail program, the
               recipient filled in only when the user said the address or
               the address book has exactly one contact of that name.

Requests: agent/cap_texts.py takes «write an email ...» and «reply to this
email ...» (draft_text) and hands the email ones over to draft_mail();
understand() below takes the forms texts.json does not have («send an
email to ...», «write Mark an email ...»; words in i18n-data/mail.json).
«Summarize this email» is rewrite_text of cap_texts (the selected text).

Guest mode: refused (the draft would use the owner's name and address book).
"""
from __future__ import annotations

from i18n import tr

from .. import guest
from .. import maildraft as M
from .. import texts as T
from .capabilities import capabilities, Outcome


def understand(text: str):
    """[("draft_mail", arguments)] for an email request texts.py does not
    take, else None (also when anything goes wrong)."""
    try:
        req = M.parse(text or "")
    except Exception:  # noqa: BLE001 - never in the way of other commands
        return None
    if req is None:
        return None
    args = {"request": req.text, "kind": "draft", "reply_language": req.said_in}
    if not req.detail:
        args["vague"] = True
    return [("draft_mail", args)]


def wants(args: dict) -> bool:
    """True when a draft_text request is about an email."""
    try:
        return M.is_mail(args.get("request") or "")
    except Exception:  # noqa: BLE001 - then it stays an ordinary draft
        return False


def _refusal() -> str:
    return tr("I'm in guest mode, so I don't prepare emails: they would use the owner's name and "
              "address book. To end guest mode, use the switch in the Control Center or in "
              "Settings › Privacy.")


def _guest_check(_args):
    if guest.active():
        return Outcome(False, _refusal(), {"log": "guest mode"})
    return None


def _sender() -> str:
    try:
        from .. import memory
        return memory.user_name()
    except Exception:  # noqa: BLE001 - then the email ends without a name
        return ""


def _flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


_REASONS = {
    "no-program": lambda: tr("No mail program is set up, so I didn't open it anywhere."),
    "not-installed": lambda: tr("Thunderbird isn't installed: click Mail in the dock to install it, "
                                "then ask me again."),
    "no-account": lambda: tr("Thunderbird has no email account yet: set one up there, then ask me "
                             "again."),
}


def _recipients(request: str, kind: str, sender_address: str):
    """(addresses for To, what to show for To, notes about it)."""
    to, shown, notes = [], [], []
    if kind == "reply":
        if not sender_address:
            notes.append(tr("To is empty: write the address there."))
        else:
            contact = M.find_address(sender_address)
            if contact:
                to.append(contact.address)
                shown.append(_contact(contact))
            else:
                notes.append(tr("To is empty: the sender's address ({address}) isn't in your address "
                                "book. Check it and write it there.").format(address=sender_address))
        return to, shown, notes
    who = M.recipients(request)
    if who.addresses:
        return list(who.addresses), list(who.addresses), notes
    profile = M.profile_dir() if who.names else ""
    for name in who.names:
        found = M.lookup(name, profile)
        if found.contact:
            to.append(found.contact.address)
            shown.append(_contact(found.contact))
        elif found.choices:
            notes.append(tr("There is more than one {name} in your address book ({choices}), so I left "
                            "them out of To: choose the right address there.").format(
                name=name, choices=", ".join(_contact(c) for c in found.choices[:4])))
        else:
            notes.append(tr("I didn't find {name} in your address book, so I left them out of To: write "
                            "the address there.").format(name=name))
    if not who.names:
        notes.append(tr("To is empty: write the address there."))
    return to, shown, notes


def _contact(c) -> str:
    return "%s <%s>" % (c.name, c.address) if c.name else c.address


@capabilities("draft_mail", "Writes an email with the local model and opens it in the mail program, "
              "for the user to check and send. It never sends anything.",
              {"request": "the user's request, as written",
               "kind": "draft, or reply to answer the selected email"}, ["request"], risk="normal",
              check=_guest_check)
def draft_mail(args):
    if guest.active():
        return Outcome(False, _refusal(), {"log": "guest mode"})
    request = " ".join((args.get("request") or "").split())
    kind = "reply" if (args.get("kind") or "") == "reply" else "draft"
    if _flag(args.get("vague")) or not request:
        return Outcome(False, tr("Who is it for, and what should it say? For example: “write an email to "
                                 "Marco to move the meeting to Thursday”."))
    message, sender_address, old_subject = "", "", ""
    if kind == "reply":
        last = None
        if _flag(args.get("from_inbox")):
            from .. import inbox                  # the email ZETA just read aloud (cap_inbox.py)
            last = inbox.last_read()
        if last is not None:
            message = last.as_text()
        else:
            message, _origin = T.selected_text()
        if not message.strip():
            return Outcome(False, tr("Select the message you want to answer (or copy it), then ask me "
                                     "again."))
        shown_message = M.original(message)
        sender_address, old_subject = shown_message.sender, shown_message.subject
        if last is not None and last.address:
            # the real sender of the email read aloud, never an address that
            # only appears in its text or display name
            sender_address = last.address
    language = M.target_language(request, args.get("reply_language") or "")
    try:
        draft = M.write(request, kind, message, language, _sender())
    except T.TextError as e:
        return Outcome(False, str(e), {"log": "mail %s: model error" % kind})
    subject = M.reply_subject(old_subject) if old_subject else draft.subject

    choice = M.mail_program()
    opened, to, shown, notes = False, [], [], []
    if choice.program:
        to, shown, notes = _recipients(request, kind, sender_address)
        uri = M.mailto(to, subject, draft.body)
        opened = len(uri) <= M.MAX_URI and M.spawn(M.compose_command(choice.program, uri))

    cut_note = tr("(I read only the first part of the message you are answering.)") if draft.cut else ""
    log = "mail %s of %d characters" % (kind, len(draft.body))
    if opened:
        lines = [tr("Here is a draft:"), ""]
        if shown:
            lines.append(tr("To: {recipients}").format(recipients=", ".join(shown)))
        if subject:
            lines.append(tr("Subject: {subject}").format(subject=subject))
        lines += ["", draft.body, ""]
        if cut_note:
            lines.append(cut_note)
        lines.append(tr("I opened it in {program}: read it over and press Send when you're ready. "
                        "I didn't send anything.").format(program=choice.program.name))
        lines += notes
        return Outcome(True, "\n".join(lines).strip(),
                       {"log": log + ", opened in %s, %d recipient(s)" % (choice.program.kind, len(to)),
                        "result": draft.text, "subject": subject, "program": choice.program.name,
                        "opened": True})

    # no mail program to open it in: the reply and the clipboard
    copied = T.copy(draft.text)
    lines = [tr("Here is a draft:"), "", draft.text, ""]
    if cut_note:
        lines.append(cut_note)
    if choice.program:
        lines.append(tr("I couldn't open {program}.").format(program=choice.program.name))
    elif choice.reason in _REASONS:
        lines.append(_REASONS[choice.reason]())
    lines.append(tr("It is on the clipboard. I didn't send anything.") if copied
                 else tr("I didn't send anything."))
    return Outcome(True, "\n".join(lines).strip(),
                   {"log": log + ", on the clipboard (%s)" % (choice.reason or "not opened"),
                    "result": draft.text, "subject": subject, "program": "", "opened": False})
