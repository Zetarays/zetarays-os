#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for «what did I miss today?» (6.0, agent/cap_summary.py,
i18n-data/summary.json):

  - the phrases, Italian and English, and what is not one (ZETA's own
    actions, the weather);
  - the card: the names when it stays under SPOKEN_WORDS words, the counts
    alone when the names would make it too long to speak in 30 seconds,
    nothing to tell;
  - each source on its own: the notifications since the last unlock (mako's
    and the saved history), the unlock time from screen time's day file,
    the downloads finished today (partial and hidden ones left out), the
    updates of a recent check only, the unread mail and its senders;
  - gather(): a source that fails is left out, the others still told;
  - the capability: read-only, content-free log, refused in guest mode.

HOME is a temporary folder; every source is faked or written here.

    python3 tools/tests/test_summary.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-summary-test-"))
os.environ["HOME"] = TMP
for key, sub in (("XDG_DATA_HOME", ".local/share"), ("XDG_STATE_HOME", ".local/state"),
                 ("XDG_CONFIG_HOME", ".config"), ("XDG_RUNTIME_DIR", "run")):
    os.environ[key] = os.path.join(TMP, sub)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
with open(os.path.join(HERE, "data", "summary.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from intelligence import guest  # noqa: E402
from intelligence.agent import agent, cap_summary as CS, journal as J  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from system import notifications as N, screentime  # noqa: E402

J.PATH = os.path.join(TMP, "journal.jsonl")
FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


NOW = datetime(2026, 12, 17, 18, 30).timestamp()
MORNING = datetime(2026, 12, 17, 9, 0).timestamp()

# ---- the phrases
for said in DATA["ask"]:
    check(understanding(said) == [("daily_summary", {})], "%r -> daily_summary (%r)" % (said, understanding(said)))
for said in DATA["not"]:
    got = understanding(said)
    check(not got or got[0][0] != "daily_summary", "%r is not the summary (%r)" % (said, got))
check(agent._plausible("daily_summary", "what did I miss") and not agent._plausible("daily_summary", "open firefox"),
      "model words")

# ---- the card
full = CS.Day(unread=3, senders=["Anna", "Marco", "Luca", "Sara"], agenda=["10:00: dentist", "17:00: call Marco"],
              notifications=4, apps=["Telegram", "Firefox"], downloads=["report.pdf", "photo.jpg"],
              updates=5, security=2, actions=3)
card = CS.compose(full)
check(card.splitlines()[0] == "Today so far:", "a head line (%r)" % card)
check("• 3 unread emails, from Anna, Marco and Luca." in card, "mail: count and at most three senders")
check("• 2 things planned today: 10:00: dentist; 17:00: call Marco." in card, "today's agenda")
check("• 4 notifications since you unlocked, from Telegram and Firefox." in card, "notifications and their apps")
check("• 2 downloads finished: report.pdf and photo.jpg." in card, "downloads")
check("• 5 updates to install, 2 for security." in card, "updates")
check("• I did 3 things on the computer." in card and "what did you do today?" in card, "ZETA's own actions")
check(len(card.split()) <= CS.SPOKEN_WORDS, "short enough to speak (%d words)" % len(card.split()))
long_day = CS.Day(unread=9, senders=["Bartholomew-Alexander"] * 1 + ["Name%d" % i for i in range(9)],
                  agenda=["%02d:00: a long appointment with many words in its title" % h for h in range(8, 14)],
                  notifications=20, apps=["App%d" % i for i in range(6)],
                  downloads=["a very long file name number %d.pdf" % i for i in range(5)], updates=1)
card = CS.compose(long_day)
check("appointment" not in card and "• 9 unread emails." in card and "• 6 things planned today." in card,
      "too long with the names: the counts alone (%r)" % card)
check(len(card.split()) <= CS.SPOKEN_WORDS, "and within the spoken budget (%d words)" % len(card.split()))
check(CS.compose(CS.Day()).startswith("Nothing you missed today"), "nothing to tell")
check(CS.compose(CS.Day(unread=0, agenda=[], notifications=0, downloads=[], updates=0, actions=0))
      .startswith("Nothing you missed today"), "zeros are nothing too")
check(CS.compose(CS.Day(unread=1, senders=["Anna"])) == "Today so far:\n• 1 unread email, from Anna.", "one email")

# ---- the unlock time
os.makedirs(screentime.folder(), exist_ok=True)
with open(screentime.day_file(screentime.day_key(NOW)), "w") as f:
    f.write("%d start x\n%d lock\n%d unlock\n%d lock\n%d unlock\n%d unlock\n" % (
        MORNING, MORNING + 60, MORNING + 120, NOW - 3600, NOW - 1800, NOW + 600))
check(CS.last_unlock(NOW) == NOW - 1800, "the last unlock before now")
check(CS.last_unlock(NOW + 86400) == datetime(2026, 12, 18).timestamp(), "no unlock that day: since midnight")

# ---- the notifications since then
stored = [{"key": "7:1", "app": "Mail", "summary": "old", "body": "", "time": int(NOW - 7200)},
          {"key": "7:2", "app": "Telegram", "summary": "hi", "body": "", "time": int(NOW - 600)}]
live = [{"id": 1, "app-name": "Mail", "summary": "old", "body": ""},
        {"id": 2, "app-name": "Telegram", "summary": "hi", "body": ""},
        {"id": 3, "app-name": "Firefox", "summary": "Download done", "body": ""},
        {"id": 4, "app-name": "Telegram", "summary": "again", "body": ""}]
n, apps = CS.notifications_since(NOW - 1800, NOW, live, 7, stored)
check(n == 3 and apps == ["Telegram", "Firefox"], "new since the unlock: the saved recent one and mako's new ones (%r %r)" % (n, apps))
check(not os.path.exists(N.history_path()), "nothing saved: reading only")
items = N.busctl_items([json.dumps({"type": "aa{sv}", "data": [[{"id": {"type": "u", "data": 5},
                                                                   "app-name": {"type": "s", "data": "Mail"},
                                                                   "summary": {"type": "s", "data": "x"}}]]}), "garbage"])
check(items == [{"id": 5, "app-name": "Mail", "summary": "x"}], "busctl replies unwrapped (%r)" % items)

# ---- the downloads finished today
DL = os.path.join(TMP, "Downloads")
os.makedirs(DL)


def put(name, when):
    path = os.path.join(DL, name)
    with open(path, "w") as f:
        f.write("x")
    os.utime(path, (when, when))


put("report.pdf", NOW - 3600)
put("photo.jpg", NOW - 60)
put("old.zip", NOW - 2 * 86400)
put(".hidden", NOW - 60)
put("big.iso.part", NOW - 60)
put("big.iso", NOW - 60)
os.makedirs(os.path.join(DL, "folder"))
check(CS.downloads_today(DL, NOW) == ["photo.jpg", "report.pdf"], "today's, newest first, no partial or hidden (%r)"
      % CS.downloads_today(DL, NOW))
check(CS.downloads_today(None, NOW) is None and CS.downloads_today(os.path.join(TMP, "none"), NOW) is None,
      "no Downloads folder: left out")

# ---- the updates of the last check
check(CS.updates(NOW, {"last_check": NOW - 3600, "available": 4, "security": 1}) == (4, 1), "a fresh check")
check(CS.updates(NOW, {"last_check": NOW - 8 * 86400, "available": 4}) == (None, 0), "an old check is not told")
check(CS.updates(NOW, {}) == (None, 0), "never checked")

# ---- the mail
from intelligence import inbox  # noqa: E402
real_recent = inbox.recent
inbox.recent = lambda n: [SimpleNamespace(unread=True, name="Anna Smith", address="a@x"),
                          SimpleNamespace(unread=True, name="Anna Smith", address="a@x"),
                          SimpleNamespace(unread=False, name="Old", address="o@x"),
                          SimpleNamespace(unread=True, name="", address="shop@x")]
check(CS.mail() == (3, ["Anna", "shop@x"]), "unread count and each sender once (%r)" % (CS.mail(),))
inbox.recent = lambda n: []
check(CS.mail() == (None, []), "no mail downloaded: left out")
inbox.recent = real_recent

# ---- gather: a failing source is left out, the rest is told
saved = {k: getattr(CS, k) for k in ("mail", "agenda", "mako", "last_unlock", "downloads_today", "updates", "actions_today")}
CS.mail = lambda: (2, ["Anna"])
CS.agenda = lambda now: 1 / 0
CS.mako = lambda: (live, 7)
CS.last_unlock = lambda now: NOW - 1800
CS.downloads_today = lambda folder, now: ["report.pdf"]
CS.updates = lambda now: (_ for _ in ()).throw(OSError("no state"))
CS.actions_today = lambda now: 0
N.save_history(stored)
day = CS.gather(NOW)
check(day.unread == 2 and day.agenda is None and day.notifications == 3 and day.downloads == ["report.pdf"]
      and day.updates is None and day.actions == 0, "gather: each source on its own (%r)" % day)

# ---- the capability
es = agent.execute("daily_summary", {})
check(es.ok and es.message.startswith("Today so far:") and "2 unread emails, from Anna" in es.message,
      "the capability tells the card (%r)" % es.message)
check(es.data["log"] == "daily summary", "the log keeps no content")
check(J.recent(1) == [], "read-only: no journal entry")
guest.start()
es = agent.execute("daily_summary", {})
check(not es.ok and es.message.startswith("I'm in guest mode"), "guest mode: refused (%r)" % es.message)
guest.stop()
for k, v in saved.items():
    setattr(CS, k, v)

import shutil  # noqa: E402
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
