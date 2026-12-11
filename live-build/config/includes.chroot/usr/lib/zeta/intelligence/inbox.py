# SPDX-License-Identifier: GPL-3.0-or-later
"""The mail Thunderbird has already downloaded, read from its own files
(read-only, nothing leaves the computer): agent/cap_inbox.py.

Thunderbird keeps each folder as an mbox file in the profile: the inbox of
an IMAP account in ImapMail/<server>/INBOX (when "keep messages on this
computer" is on, the default), of a POP account or Local Folders in
Mail/<server>/Inbox. Only the end of each file is read (the newest mail),
and the header Thunderbird writes in every message tells read, unread and
deleted apart (X-Mozilla-Status: 0x0001 read, 0x0008 deleted).

The last message read aloud is kept for a few minutes, so «reply ...»
answers it (agent/cap_mail.py).
"""
from __future__ import annotations

import email
import email.policy
import glob
import html
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from email.utils import getaddresses, parsedate_to_datetime

from i18n_data import load

from . import maildraft as M

TAIL = 6 * 1024 * 1024           # bytes read from the end of each inbox
READ, DELETED = 0x0001, 0x0008
REMEMBER_FOR = 15 * 60           # «reply» answers the message read in the last 15 minutes
_FROM_LINE = re.compile(rb"(?:^|\n)From [^\n]*\n(?=[A-Za-z][A-Za-z0-9-]*:)")


@dataclass
class Mail:
    account: str
    name: str
    address: str
    subject: str
    date: float
    unread: bool
    body: str

    @property
    def sender(self) -> str:
        return "%s <%s>" % (self.name, self.address) if self.name else self.address

    def as_text(self) -> str:
        """The message as a reply reads it (maildraft.original)."""
        return "From: %s\nSubject: %s\n\n%s" % (self.sender, self.subject, self.body)


_last = (0.0, None)


def remember(mail: Mail) -> None:
    global _last
    _last = (time.time(), mail)


def last_read() -> Mail | None:
    at, mail = _last
    return mail if mail is not None and time.time() - at < REMEMBER_FOR else None


def mailboxes(profile: str) -> list:
    """The inbox files of a Thunderbird profile (all its accounts)."""
    out = []
    for pattern in ("ImapMail/*/INBOX", "Mail/*/Inbox", "Mail/*/INBOX"):
        out += [p for p in glob.glob(os.path.join(profile, pattern)) if os.path.isfile(p)]
    return sorted(set(out))


def _text(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        content = part.get_content()
        if part.get_content_subtype() == "html":
            content = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", content)
            content = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", content)
            content = html.unescape(re.sub(r"<[^>]+>", " ", content))
    except (KeyError, LookupError, ValueError, AttributeError, UnicodeError):
        return ""
    lines = [" ".join(line.split()) for line in content.replace("\r\n", "\n").split("\n")]
    # quoted history of earlier replies: not part of this message
    cut = []
    for line in lines:
        if line.startswith(">") or re.match(load("inbox")["quoted_header"], line):
            break
        cut.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(cut)).strip()


def parse(chunk: bytes, account: str = "") -> Mail | None:
    """One message of an mbox, or None for a deleted or broken one."""
    try:
        msg = email.message_from_bytes(chunk, policy=email.policy.default)
    except (ValueError, TypeError, IndexError):
        return None
    try:
        status = int(str(msg.get("X-Mozilla-Status", "0")).strip() or "0", 16)
    except ValueError:
        status = 0
    if status & DELETED:
        return None
    try:
        pairs = getaddresses([str(msg.get("From", ""))])
    except (ValueError, TypeError):
        pairs = []
    name, address = pairs[0] if pairs else ("", "")
    try:
        date = parsedate_to_datetime(str(msg.get("Date"))).timestamp()
    except (TypeError, ValueError, IndexError):
        date = 0.0
    subject = M.one_line(str(msg.get("Subject", "") or ""))
    if not address and not subject:
        return None
    return Mail(account, name.strip('" '), address, subject, date, not status & READ, _text(msg))


def read_box(path: str, account: str = "") -> list:
    """The newest messages of one inbox, oldest first."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > TAIL:
                f.seek(size - TAIL)
            data = f.read(TAIL)
    except OSError:
        return []
    parts = _FROM_LINE.split(data)
    if size > TAIL and parts:
        parts = parts[1:]                 # the first piece starts in the middle of a message
    return [m for m in (parse(p, account) for p in parts if p.strip()) if m is not None]


def recent(limit: int = 50, profile: str | None = None) -> list:
    """The newest messages of every inbox, newest first."""
    profile = M.profile_dir() if profile is None else profile
    if not profile:
        return []
    mails = []
    for box in mailboxes(profile):
        mails += read_box(box, os.path.basename(os.path.dirname(box)))
    mails.sort(key=lambda m: m.date, reverse=True)
    return mails[:limit]


def _plain(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def find(who: str, mails: list) -> Mail | None:
    """The newest message from someone (a name or part of the address)."""
    want = [w for w in re.split(r"[\s,]+", _plain(who)) if w]
    for m in mails:
        hay = _plain(m.name + " " + m.address)
        if want and all(w in hay for w in want):
            return m
    return None


def when(ts: float, now: float | None = None) -> str:
    """A short date: «14:05» today, «Tuesday 14:05» this week, «3 Dec» before."""
    if not ts:
        return ""
    now = time.time() if now is None else now
    t, n = time.localtime(ts), time.localtime(now)
    if (t.tm_year, t.tm_yday) == (n.tm_year, n.tm_yday):
        return time.strftime("%H:%M", t)
    if 0 <= now - ts < 6 * 86400:
        return time.strftime("%a %H:%M", t)
    return time.strftime("%d %b", t).lstrip("0")
