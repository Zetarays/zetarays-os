#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's hands in the other apps (5.0, phase 2):
system/ui.py (names, matching) and agent/cap_ui.py (requests, the
confirmation of dangerous buttons, password fields, Undo of a field, the
windows never touched). The accessibility bus is replaced by a fake app;
the real one is checked in the test VM (Thunar, Firefox, Thunderbird).

    python3 tools/tests/test_ui.py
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
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-ui-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
# the Italian names and requests of this test are data: tools/tests/data/ui.json
with open(os.path.join(HERE, "data", "ui.json"), encoding="utf-8") as f:
    DATA = json.load(f)

from system import ui  # noqa: E402
from intelligence.agent import agent, capabilities as C, journal as J  # noqa: E402
from intelligence.agent import cap_ui as CU  # noqa: E402
from intelligence.agent.understanding import understanding  # noqa: E402
from intelligence import reading  # noqa: E402

J.PATH = os.path.join(TMP, "journal.jsonl")
FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


# ---- names
check(ui.norm(DATA["norm"][0]) == DATA["norm"][1], "a mnemonic and «…» are not part of a name")
check(ui.score("save", "Save") == 100 and ui.score("save", "Save As") == 80, "exact beats «starts with»")
check(ui.score("reload", "Reload") > ui.score("load", "Reload"), "a whole word beats a piece")
check(ui.score("ok", "Bookmarks") == 0, "two letters inside a word are not a match")
check(ui.score(*DATA["score_accents"]) == 80, "accents and case do not matter")

# ---- requests
for text, want in DATA["requests"]:
    want = tuple(want)
    got = understanding(text)
    check(got == [want], "%r -> %s (got %s)" % (text, want[0], got))
got = understanding(DATA["not_a_field"])
check(not got or got[0][0] != "fill_ui", "a request to write a mail to someone is not a field")

# ---- a fake app on the bus
WINDOW = {"address": "0xabc", "pid": 4242, "class": "thunderbird", "title": "Write: (no subject)"}
FIELDS = {"Subject": "", "To": "old@example.org", "Password": None}
PRESSED = []
FOCUSED = [None]
TYPED = []


def fake_run(cmd, timeout=10, input_=None, c_locale=False):
    """wtype on the fake app: ctrl+a selects all, the text replaces it."""
    if cmd and cmd[0] == "wtype":
        TYPED.append(cmd[1:])
        f = FOCUSED[0]
        if f and cmd[1:] == ["-M", "ctrl", "a", "-m", "ctrl"]:
            SELECTED[0] = True
        elif f and cmd[1] == "--":
            FIELDS[f] = cmd[2] if SELECTED[0] else FIELDS[f] + cmd[2]
            SELECTED[0] = False
        elif f and cmd[1:] == ["-k", "BackSpace"] and SELECTED[0]:
            FIELDS[f] = ""
        return 0, "", ""
    return 1, "", ""


SELECTED = [False]


def fake_call(command, window, **kw):
    if window is None:
        return {"ok": False, "error": "no-window"}
    name = kw.get("name", "")
    buttons = ["Send", "Save", "Attach", "Spelling"]
    if command in ("find", "press"):
        best = max(buttons, key=lambda b: ui.score(name, b))
        if not ui.score(name, best):
            return {"ok": False, "error": "not-found", "near": buttons}
        if command == "press":
            PRESSED.append(best)
        return {"ok": True, "name": best, "role": "push button", "path": [0, buttons.index(best)],
                "enabled": True, "app": "Thunderbird"}
    if command in ("field", "fill", "focus"):
        best = max(FIELDS, key=lambda f: ui.score(name, f))
        if not ui.score(name, best):
            return {"ok": False, "error": "not-found", "near": list(FIELDS)}
        if FIELDS[best] is None:
            return {"ok": False, "error": "password", "name": best}
        out = {"ok": True, "name": best, "old": FIELDS[best], "app": "Thunderbird"}
        if command == "fill":
            FIELDS[best] = kw.get("text", "")
        if command == "focus":
            FOCUSED[0] = best
        return out
    if command == "controls":
        return {"ok": True, "app": "Thunderbird", "buttons": buttons, "fields": ["Subject", "To"]}
    if command == "text":
        return {"ok": True, "app": "Thunderbird", "text": "Hello Marco,\nthe meeting is on Thursday at ten "
                "in the big room, bring the slides please.\nAnna"}
    return {"ok": False, "error": "unknown-command"}


from intelligence.agent import state as ST  # noqa: E402
IN_FRONT = [True]
with mock.patch.object(ui, "call", fake_call), mock.patch.object(reading, "target_window", lambda: WINDOW), \
        mock.patch.object(CU, "_focus", lambda w: IN_FRONT[0]), mock.patch.object(CU, "_in_front", lambda w: IN_FRONT[0]), \
        mock.patch.object(ST, "windows", lambda: [WINDOW]), mock.patch.object(ST, "run", fake_run):
    asked = []

    def confirm(r):
        asked.append(r.preview)
        return True

    out = agent.run_all([("press_ui", {"name": DATA["save"]})], confirm)
    check(PRESSED == ["Save"] and "I pressed “Save” in Thunderbird." == out,
          "pressing the Italian Save on an app in English: the synonym finds Save (%r)" % out)
    PRESSED.clear()
    out = agent.run_all([("press_ui_confirm", {"name": DATA["send"]})], confirm)
    check(asked == ["Press “Send” in Thunderbird"] and PRESSED == ["Send"],
          "the Italian Send: a confirmation that names the real button and the app (%s)" % asked)
    PRESSED.clear()
    asked.clear()
    out = agent.run_all([("press_ui_confirm", {"name": DATA["send"]})], lambda r: False)
    check(PRESSED == [] and "nothing was done" in out, "refused: not pressed")
    out = agent.run_all([("press_ui", {"name": "Sen"})], confirm)
    check(PRESSED == [] and "needs your confirmation" in out,
          "a vague name that lands on «Send» is not pressed without a confirmation (%r)" % out)
    out = agent.run_all([("press_ui", {"name": "Print"})], confirm)
    check("I don't find “Print”" in out and "“Send”" in out, "not found: says what there is (%r)" % out)
    out = agent.run_all([("fill_ui", {"field": DATA["subject_field"], "text": DATA["subject_text"]})], confirm)
    check(FIELDS["Subject"] == DATA["subject_text"] and "Subject" in out,
          "fill: the Italian name of the field finds Subject (%r)" % out)
    out = agent.run_all([("fill_ui", {"field": "To", "text": "anna@example.org"})], confirm)
    r = agent.execute("undo_last", {})
    check(r.ok and FIELDS["To"] == "old@example.org", "Undo puts the old text back (%s)" % FIELDS["To"])
    check(TYPED[-1] == ["--", "old@example.org"],
          "Undo types the old text back in the field")
    # audit of 10 Dec: Undo only where ZETA wrote, only if nobody typed since
    out = agent.run_all([("fill_ui", {"field": "To", "text": "anna@example.org"})], confirm)
    FIELDS["To"] = "anna@example.org, marco@example.org"          # the user went on typing
    r = agent.execute("undo_last", {})
    check(not r.ok and FIELDS["To"] == "anna@example.org, marco@example.org",
          "Undo leaves a field the user changed since (%r)" % r.message)
    FIELDS["To"] = "old@example.org"
    out = agent.run_all([("fill_ui", {"field": "To", "text": "anna@example.org"})], confirm)
    with mock.patch.object(ST, "windows", lambda: [dict(WINDOW, address="0xother")]):
        r = agent.execute("undo_last", {})
    check(not r.ok and FIELDS["To"] == "anna@example.org", "Undo never types in another window (%r)" % r.message)
    from intelligence.agent import journal as J
    entries = open(J.PATH, encoding="utf-8").read() if os.path.exists(J.PATH) else ""
    check(entries and "anna@example.org" not in entries and "old@example.org" not in entries,
          "neither the old nor the new text of a field is ever written in the journal")
    FIELDS["To"] = "old@example.org"
    TYPED.clear()
    IN_FRONT[0] = False
    out = agent.run_all([("fill_ui", {"field": "To", "text": "x@example.org"})], confirm)
    check(TYPED == [] and FIELDS["To"] == "old@example.org" and "typed nothing" in out,
          "the window did not come in front: nothing typed (%r)" % out)
    out = agent.run_all([("press_key", {"key": "Return", "name": DATA["enter"]})], confirm)
    check(TYPED == [] and "typed nothing" in out, "a key is never pressed in another window")
    IN_FRONT[0] = True
    FIELDS["Body"] = "x" * 400
    TYPED.clear()
    out = agent.run_all([("fill_ui", {"field": "Body", "text": DATA["postscript"]})], confirm)
    check(FIELDS["Body"] == "x" * 400 + " " + DATA["postscript"] and "at the end" in out,
          "a field with a long text is never replaced: the text goes at its end (%r)" % out)
    check(["-M", "ctrl", "a", "-m", "ctrl"] not in TYPED, "no «select all» on a long text")
    out = agent.run_all([("fill_ui", {"field": "Password", "text": "secret"})], confirm)
    check(FIELDS["Password"] is None and "password" in out.lower(), "never a password field (%r)" % out)
    log = open(agent.LOG, encoding="utf-8").read()
    check(DATA["subject_text"] not in log and "anna@example.org" not in log, "what is typed in a field is not in actions.log")
    out = agent.run_all([("list_ui", {})], confirm)
    check("“Send”" in out and "“Subject”" in out, "'what can I press?' lists buttons and fields")
    doc = reading.screen_text()
    check("meeting is on Thursday" in doc.text, "reading the window uses its own text, no capture")
    # a plan across hands: fill, then press with its one confirmation
    PRESSED.clear()
    asked.clear()
    FIELDS["Subject"] = ""
    from intelligence.agent import understanding as U
    out = agent.run_all(U.Plan([("fill_ui", {"field": "Subject", "text": DATA["greeting"]}),
                                ("press_ui_confirm", {"name": "Send"})], DATA["steps_fill_send"]), confirm)
    check(len(asked) == 1 and FIELDS["Subject"] == DATA["greeting"] and PRESSED == ["Send"] and "Press “Send” in Thunderbird" in asked[0],
          "a plan: fill and send, one confirmation that names the real button (%r)" % asked)
    # the card said one button, the step finds another: asked again
    PRESSED.clear()
    asked.clear()
    found = iter(["Send", "Send later"])
    real_call = fake_call

    def moving_call(command, window, **kw):
        out = real_call(command, window, **kw)
        if command == "find" and out.get("ok"):
            out = dict(out, name=next(found, "Send later"))
        return out
    with mock.patch.object(ui, "call", moving_call):
        out = agent.run_all(U.Plan([("fill_ui", {"field": "Subject", "text": DATA["greeting"]}),
                                    ("press_ui_confirm", {"name": "Send"})], DATA["steps_fill_send"]), confirm)
    check(len(asked) == 2 and "Send later" in asked[1], "a step whose button changed after the card is asked again (%r)" % asked)
    # second audit of 10 Dec: the card was shown for one compose window, the
    # step finds another one of the same app: same words, asked again
    PRESSED.clear()
    asked.clear()
    from intelligence import reading as RD
    windows = iter([WINDOW, dict(WINDOW, address="0xsecond")])
    last = [WINDOW]

    def next_window():
        last[0] = next(windows, last[0])
        return last[0]
    with mock.patch.object(RD, "target_window", next_window), \
            mock.patch.object(CU, "_in_front", lambda w: True):
        out = agent.run_all(U.Plan([("press_ui_confirm", {"name": "Send"}), ("list_ui", {})],
                                   DATA["steps_send_list"]), confirm)
    check(len(asked) == 2, "a confirmed step that now acts on another window of the same app is asked again (%r)" % asked)
    # the lock screen is never typed into
    with mock.patch.object(CU, "_screen_locked", lambda: True):
        r = agent.execute("press_key", {"key": "Return"})
    check(not r.ok, "nothing is typed while the screen is locked (%r)" % r.message)
    check(CU._dangerous("Don’t Save") and all(CU._dangerous(b) for b in DATA["dangerous"])
          and not CU._dangerous(DATA["save"]), "dangerous buttons, accents and curly apostrophes")

with mock.patch.object(ui, "call", fake_call), \
        mock.patch.object(reading, "target_window", lambda: dict(WINDOW, **{"class": "polkit-mate-authentication-agent-1"})):
    out = agent.run_all([("press_ui", {"name": "Authenticate"})], lambda r: True)
    check("never touch" in out, "a password prompt is never touched (%r)" % out)
with mock.patch.object(reading, "target_window", lambda: None):
    out = agent.run_all([("press_ui", {"name": "Save"})], lambda r: True)
    check("no window" in out, "no window: says so (%r)" % out)

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
