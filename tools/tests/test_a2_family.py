#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the family through memory (package 5.1, items 18 and 19):

  "write to my wife that I'll be late": the name memory knows, then an
  email DRAFT (agent/cap_mail.py draft_mail, here a recorder: never sent);
  "call my daughter": her number in Thunderbird's address book (a fake
  profile here), the dialer opened on the paired phone (a fake phone);
  "my daughter's birthday is May 5": kept, then once "Shall I remind you
  every year?"; yes makes a yearly reminder (timeparse
  "yearly:<month>-<day>", reminders.py, agenda.rrule).

The Italian sentences are in data/a2.json ("family_phrases" and others).

No systemd, no phone, no mail program: reminders.RUN is a recorder, the
phone module answers from a list.

    python3 tools/tests/test_a2_family.py
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-a2-family-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ.pop("XDG_CONFIG_HOME", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
with open(os.path.join(HERE, "data", "a2.json"), encoding="utf-8") as f:
    DATA = json.load(f)
P = DATA["family_phrases"]                # the Italian sentences of this file

from intelligence import agenda, memory as M, phone, reminders as R, store, timeparse as T  # noqa: E402
from intelligence.agent import capabilities as K, cap_memory as CM, cap_phone, cap_reminders as CR  # noqa: E402
from intelligence.agent.capabilities import Outcome  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ yearly in timeparse
NOW = datetime(2026, 12, 14, 10, 0)
for sentence, repeat, when in DATA["yearly"]:
    r = T.parse(sentence, NOW)
    check("yearly %r" % sentence, r.repeat == repeat and r.when is not None
          and r.when.strftime("%Y-%m-%d %H:%M") == when, "%s %s %s" % (r.repeat, r.when, r.problem))
r = T.parse(P["no_date"], NOW)
check("yearly without a date: asked", r.problem == T.NO_TIME and r.question, str((r.problem, r.question)))
r = T.parse("every year on February 30 at 9", NOW)
check("yearly on a date that doesn't exist", r.problem in (T.INVALID, T.NO_TIME) and r.when is None, str(r.problem))
nxt = T.next_occurrence
check("next: this year", nxt("yearly:12-20", 9, 0, NOW) == datetime(2026, 12, 20, 9, 0))
check("next: next year", nxt("yearly:5-5", 9, 0, NOW) == datetime(2027, 5, 5, 9, 0))
check("next: today, later", nxt("yearly:12-14", 11, 0, NOW) == datetime(2026, 12, 14, 11, 0))
check("next: today, past", nxt("yearly:12-14", 9, 0, NOW) == datetime(2027, 12, 14, 9, 0))
check("next: February 29 in a leap year", nxt("yearly:2-29", 9, 0, datetime(2027, 3, 1)) == datetime(2028, 2, 29, 9, 0))
check("next: February 29 otherwise the 28th", nxt("yearly:2-29", 9, 0, NOW) == datetime(2027, 2, 28, 9, 0))
check("next: a bad repeat", nxt("yearly:13-1", 9, 0, NOW) is None and nxt("yearly:x", 9, 0, NOW) is None)
check("describe yearly", T.describe_repeat("yearly:5-5") == "every year on May 5", T.describe_repeat("yearly:5-5"))
check("rrule yearly", agenda.rrule("yearly:5-5") == "FREQ=YEARLY;BYMONTH=5;BYMONTHDAY=5", agenda.rrule("yearly:5-5"))
check("rrule monthly unchanged", agenda.rrule("monthly:5") == "FREQ=MONTHLY;BYMONTHDAY=5")


# ================================================================ the reminders
class Manager:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, timeout=20):
        self.calls.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 0, "active", ""
        return 0, "", ""


R.RUN = Manager()
CR.NOW = lambda: NOW
CM.NOW = lambda: NOW

# ================================================================ the birthday and the offer
mem = M.Memory()
mem.learn(P["daughter_name"])
check("offer: the statement understood",
      CM.understand(P["birthday"]) ==
      [("remember_birthday", {"text": P["birthday"]})])
check("offer: not a question", CM.understand(P["birthday"] + "?") is None)
said = CM.run(P["birthday"])
check("offer: kept", "I'll remember it" in said and any(f.slot == "birthday:daughter" for f in store.list_facts()),
      said)
check("offer: asked", said.endswith("Shall I remind you every year?"), said)
said = CM.run(P["yes"])
items = R.Store().pending()
check("offer: yes makes the reminder", any(i.repeat == "yearly:5-5" for i in items),
      str([(i.text, i.repeat) for i in items]) + " " + str(said))
item = next((i for i in items if i.repeat == "yearly:5-5"), None)
check("offer: the reminder says her name", item is not None and "Giulia" in item.text, item and item.text)
check("offer: on May 5 at 9", item is not None and datetime.fromtimestamp(item.due) == datetime(2027, 5, 5, 9, 0),
      item and str(datetime.fromtimestamp(item.due)))
check("offer: only once", CM.understand(P["yes"]) is None)
said = CM.run(P["birthday"])
check("offer: asked once per person", "every year" not in said, said)
said = CM.run(P["son_birthday"])
check("offer: another person, asked", said.endswith("Shall I remind you every year?"), said)
said = CM.run(P["no"])
check("offer: no", said == "Ok, no reminder.", said)
check("offer: no reminder made", not any(i.repeat == "yearly:6-3" for i in R.Store().pending()))
said = CM.run("my wife's birthday is on March 3")
check("offer: english", said.endswith("Shall I remind you every year?"), said)
CM.run(P["other"])                         # something else: the question is gone
check("offer: gone after another sentence", CM.understand("yes") is None)
said = CM.run("my mother's birthday is on April 9")
CM._OFFER["at"] -= CM.OFFER_SECONDS + 1
check("offer: gone after a while", CM.understand("yes") is None)
CM._OFFER.clear()
said = CM.run(P["sister_birthday_long"])
check("offer: a longer sentence is left to the model turn", "every year" not in (said or ""), said)
flag = os.path.join(TMP, "zeta", M.PAUSE_FLAG)
os.makedirs(os.path.dirname(flag), exist_ok=True)
open(flag, "w").close()
said = CM.run(P["grandmother_birthday"])
check("offer: guest/paused keeps nothing", not any(f.slot == "birthday:grandmother" for f in store.list_facts()), said)
os.unlink(flag)
mem.set_auto(False)
said = CM.run(P["aunt_birthday"])
check("offer: 'Remember by herself' off: not taken here", said is None or "every year" not in said, said)
mem.set_auto(True)
mem.clear("facts")
check("forget everything: offers forgotten", not M.Memory._prefs().get("yearly_asked"))

# ================================================================ contacts: write
mem.learn(P["wife_name"])
mem.learn("my son is called Luca")
mem.learn(P["daughter_name"])
DRAFTS = []
K.REGISTRY["draft_mail"].execute = lambda a: (DRAFTS.append(dict(a)), Outcome(True, "draft opened"))[1]
K.REGISTRY["draft_mail"].check = None
for sentence, rel, rest, lang in DATA["contacts_write"]:
    got = CM.understand(sentence)
    check("write understood %r" % sentence, got and got[0][0] == "contact_mail" and got[0][1]["rel"] == rel
          and got[0][1]["rest"] == rest and got[0][1]["lang"] == lang, str(got))
DRAFTS.clear()
said = CM.run(P["write_wife"])
check("write: a draft for Anna", DRAFTS and DRAFTS[-1]["request"] == P["draft_wife"]
      and DRAFTS[-1]["kind"] == "draft", str(DRAFTS))
check("write: never sent", said == "draft opened" and all("send" not in d for d in DRAFTS), said)
said = CM.run("write to my son that dinner is at 8")
check("write: english", DRAFTS[-1]["request"] == "write an email to Luca that dinner is at 8", str(DRAFTS[-1]))
DRAFTS.clear()
said = CM.run(P["write_father"])
check("write: name unknown", "I don't know the name of %s yet" % P["your_father"] in said and not DRAFTS, said)
said = CM.run(P["write_wife_empty"])
check("write: nothing to say: asked", "What should the email to Anna say?" in said and not DRAFTS, said)
for sentence in DATA["not_contacts"]:
    got = CM.understand(sentence)
    check("not a contact %r" % sentence, not got or got[0][0] not in ("contact_mail", "call_contact"), str(got))

# ================================================================ contacts: call
for sentence, rel in DATA["contacts_call"]:
    got = CM.understand(sentence)
    check("call understood %r" % sentence, got and got[0][0] == "call_contact" and got[0][1]["rel"] == rel, str(got))
check("call: asks first", K.REGISTRY["call_contact"].risk == "confirm")
check("call: never in the action log", getattr(K.REGISTRY["call_contact"], "private", False))

TB = os.path.join(TMP, ".thunderbird")
PROFILE = os.path.join(TB, "abc.default-esr")
os.makedirs(PROFILE)
with open(os.path.join(TB, "profiles.ini"), "w") as f:
    f.write("[Profile0]\nName=default\nIsRelative=1\nPath=abc.default-esr\nDefault=1\n")
con = sqlite3.connect(os.path.join(PROFILE, "abook.sqlite"))
con.execute("CREATE TABLE properties (card TEXT, name TEXT, value TEXT)")
for card, props in {"c1": {"DisplayName": "Giulia Smith", "PrimaryEmail": "giulia@example.org",
                           "CellularNumber": "+39 333 123 4567"},
                    "c2": {"DisplayName": "Anna Smith", "_vCard": "BEGIN:VCARD\nFN:Anna Smith\n"
                           "TEL;TYPE=cell:+39 347 765 4321\nEND:VCARD"}}.items():
    for k, v in props.items():
        con.execute("INSERT INTO properties VALUES (?, ?, ?)", (card, k, v))
con.commit()
con.close()
check("numbers: legacy property", CM._phone_numbers("Giulia") == ["+393331234567"], str(CM._phone_numbers("Giulia")))
check("numbers: vCard", CM._phone_numbers("Anna") == ["+393477654321"], str(CM._phone_numbers("Anna")))
check("numbers: nobody", CM._phone_numbers("Luca") == [])

calls = []
phone.installed = lambda: True
phone.load_config = lambda: {"enabled": True}
phone.devices = lambda details=True: [phone.Device("abc123", "Pixel", paired=True, reachable=True, kind="phone")]
phone.run = lambda argv, timeout=10: (calls.append(list(argv)), (0, "", ""))[1]
asked = []


def confirm(request):
    asked.append(request)
    return True


from intelligence.agent import agent  # noqa: E402
said = agent.run_all(CM.understand(P["call_daughter"]), confirm)
check("call: asked first", asked and "Giulia" in asked[-1].preview and "+393331234567" in asked[-1].preview, str(asked))
check("call: the dialer opened", calls and calls[-1][-2:] == ["--share", "tel:+393331234567"], str(calls))
check("call: said", "press Call" in said, said)
calls.clear()
said = agent.run_all(CM.understand("call my son"), confirm)
check("call: no number", "didn't find a phone number for Luca" in said and not calls, said)
phone.load_config = lambda: {"enabled": False}
said = agent.run_all(CM.understand(P["call_wife"]), confirm)
check("call: phone link off: said, with the number", "phone link is off" in said and "+393477654321" in said
      and not calls, said)
said = agent.run_all(CM.understand(P["call_grandfather"]), confirm)
check("call: name unknown", "I don't know the name of %s yet" % P["your_grandfather"] in said, said)
_ = cap_phone

shutil.rmtree(TMP, ignore_errors=True)
print("test_a2_family: %d passed, %d failed" % (passed, failed))
if failed:
    sys.exit(1)
print("OK")
