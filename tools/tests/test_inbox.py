#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for reading the mail Thunderbird downloaded (5.0):
intelligence/inbox.py and agent/cap_inbox.py, plus «reply that ...» going
to draft_mail with the message just read.

A fake Thunderbird profile with an mbox inbox in Thunderbird's format (read,
unread, deleted, HTML, quoted history) is made in a temporary folder.

    python3 tools/tests/test_inbox.py
"""
import json
import os
import sys
import tempfile
import time
from email.utils import format_datetime
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
# the Italian mail and requests of this test are data: tools/tests/data/inbox.json
with open(os.path.join(HERE, "data", "inbox.json"), encoding="utf-8") as f:
    DATA = json.load(f)
MAIL = DATA["mails"]

from intelligence import guest as GUEST, inbox as I  # noqa: E402
from intelligence.agent import understanding as U  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_inbox as CI  # noqa: E402

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def message(sender, subject, body, status, when, html=False):
    date = format_datetime(datetime.fromtimestamp(when, timezone.utc))
    kind = "text/html" if html else "text/plain"
    return ("From - Thu Dec 10 09:00:00 2026\n"
            "X-Mozilla-Status: %04x\nX-Mozilla-Status2: 00000000\n"
            "From: %s\nTo: me@example.org\nSubject: %s\nDate: %s\n"
            "MIME-Version: 1.0\nContent-Type: %s; charset=utf-8\nContent-Transfer-Encoding: 8bit\n\n%s\n\n"
            % (status, sender, subject, date, kind, body))


now = time.time()
MEETING, PHOTOS, REPLY = MAIL["meeting"], MAIL["photos"], MAIL["reply"]
BOX = "".join([
    message(MEETING["sender"], MEETING["subject"], MEETING["body"], 0x0001, now - 3 * 86400),
    message(PHOTOS["sender"], PHOTOS["subject"], PHOTOS["body"], 0x0000, now - 3600, html=True),
    message("Spam <spam@example.com>", "Deleted one", "gone", 0x0009, now - 1800),
    message(REPLY["sender"], REPLY["subject"], REPLY["body"], 0x0000, now - 600),
])

with tempfile.TemporaryDirectory() as profile:
    box = os.path.join(profile, "ImapMail", "imap.example.org", "INBOX")
    os.makedirs(os.path.dirname(box))
    with open(box, "w", encoding="utf-8") as f:
        f.write(BOX)
    open(box + ".msf", "w").close()
    check(I.mailboxes(profile) == [box], "the IMAP inbox is found (the .msf index is not a mailbox)")
    mails = I.recent(profile=profile)
    check(len(mails) == 3, "deleted messages are left out (%d)" % len(mails))
    check([m.subject for m in mails] == [REPLY["subject"], PHOTOS["subject"], MEETING["subject"]], "newest first")
    check([m.unread for m in mails] == [True, True, False], "read and unread from X-Mozilla-Status")
    check(mails[1].name == "Anna Bianchi" and mails[1].address == "anna@example.org", "the sender's name and address")
    check(mails[1].body.replace("\n\n", "\n") == DATA["photos_text"],
          "HTML becomes plain text (%r)" % mails[1].body)
    check(mails[0].body == DATA["reply_text"], "the quoted history of a reply is left out")
    check(mails[2].body == DATA["meeting_text"], "an Italian '... wrote:' history is left out too")
    check(I.find("marco", mails) is mails[0] and I.find("Bianchi", mails) is mails[1], "find by name, newest first")
    check(I.find("anna@example", mails) is mails[1] and I.find("nobody", mails) is None, "find by address; nothing")
    # a big inbox: only its end is read, the cut message is skipped
    with mock.patch.object(I, "TAIL", len(BOX.encode()) - 40):
        tail = I.read_box(box)
    check(len(tail) == 2 and tail[-1].subject == REPLY["subject"], "only the end of a big inbox is read")

    # the capabilities, on this profile
    with mock.patch.object(I.M, "profile_dir", lambda: profile), mock.patch.object(GUEST, "active", lambda: False):
        r = C.REGISTRY["check_mail"].execute({})
        check(r.ok and r.message.startswith("You have 2 unread emails:") and "Anna Bianchi: %s" % PHOTOS["subject"] in r.message,
              "check_mail: the unread ones (%r)" % r.message.split("\n")[0])
        r = C.REGISTRY["read_mail"].execute({"sender": "anna"})
        check(r.ok and "From: Anna Bianchi <anna@example.org>" in r.message and DATA["photos_start"] in r.message,
              "read_mail: one message, its sender and text")
        check(I.last_read() is not None and I.last_read().address == "anna@example.org", "the message read is kept")
        r = C.REGISTRY["read_mail"].execute({"sender": ""})
        check(r.ok and REPLY["subject"] in r.message, "read_mail without a name: the latest")
        r = C.REGISTRY["read_mail"].execute({"sender": "giulia"})
        check(not r.ok and "giulia" in r.message, "read_mail: nobody with that name")
        got = U.understanding(DATA["reply_after_reading"])
        check(got and got[0][0] == "draft_mail" and got[0][1].get("kind") == "reply" and got[0][1].get("from_inbox"),
              "after reading, a 'reply that ...' request is a reply to that message")
        # 14 Dec: a bare «reply» asks what to answer; the answer then makes the draft
        CI._asked[0] = 0.0
        for said in DATA["reply_answers"]:
            got = U.understanding(said)
            check(not got or got[0][0] != "draft_mail", "%r before the question is not a reply (%s)" % (said, got))
        for said in DATA["reply_bare"]:
            got = U.understanding(said)
            check(got == [("ask_reply", {})], "%r after reading asks what to answer (%s)" % (said, got))
        r = C.REGISTRY["ask_reply"].execute({})
        check(r.ok and "Marco" in r.message and "?" in r.message, "ask_reply names the sender and asks (%r)" % r.message)
        for said in DATA["reply_answers"]:
            got = U.understanding(said)
            check(got and got[0][0] == "draft_mail" and got[0][1].get("kind") == "reply"
                  and got[0][1].get("from_inbox") and got[0][1].get("request") == said,
                  "%r right after the question is the reply (%s)" % (said, got))
        CI._asked[0] -= CI.ASK_SECONDS + 1
        got = U.understanding(DATA["reply_answers"][0])
        check(not got or got[0][0] != "draft_mail", "the question is forgotten after two minutes (%s)" % got)
        seen = {}

        def fake_write(request, kind, message, language, sender):
            seen.update(kind=kind, message=message)
            raise CI.M.T.TextError("stop here") if hasattr(CI.M, "T") else RuntimeError

        from intelligence.agent import cap_mail as CM
        with mock.patch.object(CM.M, "write", fake_write), mock.patch.object(CM.guest, "active", lambda: False):
            try:
                CM.draft_mail({"request": DATA["reply_request"], "kind": "reply", "from_inbox": True})
            except Exception:  # noqa: BLE001 - only what reached the writer matters here
                pass
        check(seen.get("kind") == "reply" and "From: " + REPLY["sender"] in seen.get("message", ""),
              "the reply is written from the message just read, not the clipboard")
    with mock.patch.object(I.M, "profile_dir", lambda: ""), mock.patch.object(GUEST, "active", lambda: False):
        r = C.REGISTRY["check_mail"].execute({})
        check(not r.ok and "Thunderbird" in r.message, "no Thunderbird profile: says what to do")
    with mock.patch.object(GUEST, "active", lambda: True):
        check(not C.REGISTRY["check_mail"].check({}).ok, "guest mode: the owner's mail is not read")

# ---- the requests ----
I._last = (0.0, None)
for text, name in DATA["requests"]:
    got = U.understanding(text)
    check(bool(got) and got[0][0] == name, "%r -> %s (got %s)" % (text, name, got))
for said in DATA["reply_bare"]:
    got = U.understanding(said)
    check(not got or got[0][0] not in ("ask_reply", "draft_mail"), "%r with nothing read is not a reply (%s)" % (said, got))
check(not C.REGISTRY["ask_reply"].execute({}).ok, "ask_reply with nothing read says to read one first")
check(U.understanding(DATA["reply_nothing_read"]) is None or
      U.understanding(DATA["reply_nothing_read"])[0][0] != "draft_mail",
      "a 'reply that ...' request with nothing read: not a reply to an old message")
check(I.when(now - 60, now).count(":") == 1, "a time today is just the hour")

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
