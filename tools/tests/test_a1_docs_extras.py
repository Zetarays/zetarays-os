#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for two 5.1 pieces of agent A1:

- «where did I put the insurance letter?» (agent/cap_docsearch.py): the
  words that name the file, files found by name and files found inside,
  one numbered list for «open the second one», guest mode refused;
- the small promises (agent/cap_extras.py): «which version do I have?»,
  «change the wallpaper» (the next ZETA RAYS wallpaper, with Undo).

The name search, the content index and zeta-wallpaper are fakes. Italian
test sentences are data (tools/tests/data/a1_phrases.json covers the
understanding; here the words of a question are data too:
tools/tests/data/a1_docs.json).

    python3 tools/tests/test_a1_docs_extras.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-docs-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence import documents as D  # noqa: E402
from intelligence import guest  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402
from intelligence.agent import cap_docsearch as DS  # noqa: E402
from intelligence.agent import cap_extras as EX  # noqa: E402
from intelligence.agent import cap_undo  # noqa: E402
from intelligence.agent import state as S  # noqa: E402

with open(os.path.join(HERE, "data", "a1_docs.json"), encoding="utf-8") as f:
    DATA = json.load(f)
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ documents
for said, words in DATA["keywords"]:
    check("keywords of %r" % said, DS.keywords(said) == words, str(DS.keywords(said)))

DOCS = os.path.join(TMP, "Documents")
for rel in ("Insurance letter 2026.pdf", "insurance/policy.pdf", "letters/to bank.odt", "Preventivo cucina.pdf"):
    p = os.path.join(DOCS, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").close()
os.makedirs(os.path.join(DOCS, "insurance letters old"))     # a folder: left out


def fake_search(args):
    q = S.norm(args["text"])
    found = []
    for root, dirs, files in os.walk(TMP):
        for n in dirs + files:
            if q in S.norm(n):
                found.append(os.path.join(root, n))
    return C.Outcome(True, "", {"found": found})


remembered = []
inside = [D.Hit(os.path.join(DOCS, "letters", "to bank.odt"), "to bank.odt", "the insurance letter is attached", 2)]
with mock.patch.object(C, "search_files", fake_search), \
        mock.patch.object(D, "index_state", lambda: (40, False)), \
        mock.patch.object(D, "find", lambda text, *a, **k: list(inside)), \
        mock.patch.object(D, "remember_found", lambda files: remembered.append(files)):
    es = DS.find_document({"text": "the insurance letter"})
    lines = es.message.splitlines()
    check("both groups shown", es.ok and lines[0] == "By name:" and "Inside the files:" in lines, es.message)
    check("by name: every word first, files only", lines[1] == "1. ~/Documents/Insurance letter 2026.pdf"
          and not any("letters old" in x for x in lines), es.message)
    check("inside: with the page and the sentence", any(x.startswith("2. ~/Documents/letters/to bank.odt, page 2")
                                                        for x in lines) and "«the insurance letter is attached»" in es.message, es.message)
    check("one list for «open the second one»", remembered and [f["path"] for f in remembered[-1]] ==
          [os.path.join(DOCS, "Insurance letter 2026.pdf"), os.path.join(DOCS, "letters", "to bank.odt")],
          str(remembered[-1:]))
    check("the log has no sentence", "attached" not in es.data["log"], es.data["log"])
    es = DS.find_document({"text": "il preventivo"})
    check("Italian question", es.ok and "Preventivo cucina.pdf" in es.message, es.message)
    inside.clear()
    es = DS.find_document({"text": "dentist bill"})
    check("nothing found: said plainly", es.ok and "dentist bill" in es.message and not es.data["found"], es.message)
    es = DS.find_document({"text": "the"})
    check("no words: asked", not es.ok, es.message)

with mock.patch.object(guest, "active", lambda: True):
    es = C.REGISTRY["find_document"].check({"text": "insurance"})
    check("guest mode: refused before searching", es is not None and not es.ok, str(es))

with mock.patch.object(C, "search_files", fake_search), \
        mock.patch.object(D, "index_state", lambda: (0, False)), \
        mock.patch.object(D, "remember_found", lambda files: None):
    es = DS.find_document({"text": "insurance letter"})
    check("no content index: name results, and why the inside is missing", es.ok and
          "Insurance letter 2026.pdf" in es.message and D.no_index_message() in es.message, es.message)

# ================================================================ version
RAN = []


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    RAN.append(cmd)
    if cmd[0] == "dpkg-query":
        return 0, "5.1", ""
    return 0, "", ""


from system import release  # noqa: E402
with mock.patch.object(release, "os_release", lambda: {"NAME": "ZETA RAYS OS", "VERSION_ID": "5.0"}):
    EX.RUN = fake_run
    es = EX.os_version({})
    check("version", es.ok and es.message.startswith("You have ZETA RAYS OS 5.0. Desktop update installed: 5.1."),
          es.message)
    EX.RUN = lambda cmd, timeout=10, **k: (1, "", "not installed")
    es = EX.os_version({})
    check("version without the package", es.ok and "Desktop update" not in es.message, es.message)
with mock.patch.object(release, "os_release", lambda: {}):
    check("no os-release: told", not EX.os_version({}).ok)

# ================================================================ wallpaper
GALLERY = [("/w/black.jpg", "Black pyramid", "/w/t/black.jpg"), ("/w/blue.jpg", "Blue pyramid", "/w/t/blue.jpg"),
           ("/w/red.jpg", "Red waves", "/w/t/red.jpg")]
check("next after the current", EX.next_of("/w/blue.jpg", GALLERY) == ("/w/red.jpg", "Red waves"))
check("after the last: the first", EX.next_of("/w/red.jpg", GALLERY) == ("/w/black.jpg", "Black pyramid"))
check("a custom image: the first", EX.next_of("/home/u/cat.png", GALLERY)[0] == "/w/black.jpg")

CONF = cap_undo.WALLPAPER_CONF
os.makedirs(os.path.dirname(CONF), exist_ok=True)
with open(CONF, "w") as f:
    json.dump({"path": "/w/blue.jpg"}, f)


def wallpaper_run(cmd, timeout=10, input_=None, c_locale=False):
    if cmd[:2] == ["zeta-wallpaper", "get"]:
        with open(CONF) as f:
            return 0, json.load(f).get("path", "") + "\nfill", ""
    if cmd[:2] == ["zeta-wallpaper", "set"]:
        with open(CONF, "w") as f:
            json.dump({"path": cmd[2]}, f)
        return 0, "", ""
    return 0, "", ""


from system import wallpapers  # noqa: E402
EX.RUN = wallpaper_run
with mock.patch.object(wallpapers, "listing", lambda: GALLERY):
    es = EX.next_wallpaper({})
    check("next wallpaper", es.ok and "Red waves" in es.message and json.load(open(CONF))["path"] == "/w/red.jpg",
          es.message)
    u = es.data.get("undo") or {}
    check("Undo back to the previous wallpaper", u.get("op") == "wallpaper" and u.get("previous") == "/w/blue.jpg"
          and u.get("left") == "/w/red.jpg", str(u))
    es = EX.next_wallpaper({})
    check("again: the next one", es.ok and json.load(open(CONF))["path"] == "/w/black.jpg", es.message)
with mock.patch.object(wallpapers, "listing", lambda: []):
    check("no wallpapers: told", not EX.next_wallpaper({}).ok)

print("OK a1 docs and extras: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
