#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the FX-AGENT fixes of «ZETA uses the computer» (VM-S B6, B7, B10).

- B10: the clicks that answer ZETA's confirmation card («Allow», «Don't ask
  again for this app») are not the user taking over, and the keyboard the
  card took from the window ZETA works in goes back to it, so the look after
  the card sees the same window. A dialog that really came during the card
  still stops the step (AUD-F F2 unchanged).
- B7: the element numbers of the list («(number 16)», «(num 16)», «#16»)
  are not in what the user reads (plan card, say, done, ask); the learned
  routine card and the plan card say «1 step», not «1 steps».
- B6: the step lines the user reads are numbered from 1 with no gap; the
  planner is told there is no Start button or Windows key and to plan only
  the steps the goal asks for.

No Hyprland, no AT-SPI, no model: fakes stand in for them.

    python3 tools/tests/test_fxag_fixes.py
"""
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-fxag-test-"))
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, ".local", "share")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from intelligence.agent import agent, capabilities as Caps  # noqa: E402,F401 - registers every capability
from intelligence.agent import cap_computer as CC  # noqa: E402
from intelligence.agent import computer as C  # noqa: E402
from system import computer_io as IO  # noqa: E402

agent.LOG = os.path.join(TMP, "actions.log")
with open(os.path.join(HERE, "data", "fxag_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)
FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def item(n, role, name, box=(0, 0, 0, 0), state=""):
    return {"n": n, "role": role, "name": name, "box": list(box), "state": state}


def obs_of(items, title="Write: Anna"):
    return {"items": list(items), "image": "", "hash": "h", "screen": [1000, 1000], "text": "",
            "frame": [0, 0, 1000, 1000],
            "window": {"class": "thunderbird", "title": title, "app": "Mail", "address": "0xa1"}}


LATER, SEND = item(1, "push button", "Later", (0, 0, 50, 20)), item(2, "push button", "Send", (60, 0, 50, 20))
CHAT = obs_of([LATER, SEND, item(3, "entry", "Message", (0, 40, 300, 60), "focused editable")])
# the same window while ZETA's card has the keyboard: nothing in it is focused
CHAT_AWAY = obs_of([LATER, SEND, item(3, "entry", "Message", (0, 40, 300, 60), "editable")])
# a dialog came up in the window during the card and took its keyboard
DIALOG = obs_of([item(1, "push button", "Delete conversation", (0, 0, 50, 20), "focused"),
                 item(2, "push button", "Cancel", (60, 0, 50, 20))])
FRAMES = [CHAT, CHAT_AWAY, DIALOG]


class CardIO:
    """Fake eyes and hands with what computer_io.answering does: input
    while the card is shown is the answer; the keyboard comes back when the
    card took it (frame 1 -> frame 0)."""

    def __init__(self, k=0, give_back=True):
        self.k, self.give_back = k, give_back
        self.inside, self.took = 0, False
        self.acts, self.windows = [], []

    def begin(self, on_stop, mode="drive"):
        return "handle"

    def end(self, handle):
        pass

    def status(self, handle, text):
        pass

    def user_input(self):
        """The user clicks (on the card, when it is shown)."""
        if not self.inside:
            self.took = True

    def user_took_over(self, handle):
        took, self.took = self.took, False
        return took

    def answering(self, handle, window):
        io = self

        class Card:
            def __enter__(self):
                io.inside += 1
                io.windows.append((handle, (window or {}).get("address")))

            def __exit__(self, *exc):
                io.inside -= 1
                if io.give_back and io.k == 1:
                    io.k = 0
                return False
        return Card()

    def observe(self, window=None, want_image=False, whole_screen=False):
        o = dict(FRAMES[self.k])
        o["hash"] = "h%d-%d" % (self.k, len(self.acts))
        return o

    def act(self, action, obs, mode):
        self.acts.append(action)
        return True, ""


class NoCardIO(CardIO):
    """Hands from before the fix: no answering()."""
    answering = None


class Model:
    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def __call__(self, system, user, image=""):
        self.prompts.append((system, user))
        return self.replies.pop(0) if self.replies else 'done "ok"'


def run(replies, io, confirm, goal="send it", **kw):
    model = Model(replies)
    r = C.run(goal, model, io, settings={"mode": "background"}, log=lambda x: None, sleep=lambda s: None,
              locked=lambda: False, confirm=confirm, **kw)
    return r, model


# ================================================================ B10, the loop
def click_always(io, k=None, click=True):
    def confirm(card, money):
        if click:
            io.user_input()              # the click on «Don't ask again for this app»
        if k is not None:
            io.k = k
        return "always"
    return confirm


io = CardIO()
r, model = run(['press 2', 'done "sent"'], io, click_always(io))
check(r.status == "done" and [a.get("n") for a in io.acts] == [2],
      "B10: the click on «Don't ask again» is the answer, not taking over: the session goes on (%s)" % r.status)
check(io.windows == [("handle", "0xa1")], "B10: the card is shown inside io.answering, for the window judged")
io = CardIO()
r, model = run(['press 2', 'done "sent"'], io, lambda card, money: io.user_input() or True)
check(r.status == "done", "B10: the same for «Allow»")
io = NoCardIO()
r, model = run(['press 2', 'done "sent"'], io, lambda card, money: True)
check(r.status == "done" and len(io.acts) == 1, "B10: hands without answering(): the card works as before")

# the user really takes over after the card: still a pause
class TakesOver(CardIO):
    def act(self, action, obs, mode):
        self.took = True                 # the user's own click while ZETA acts... after the card
        return super().act(action, obs, mode)


io = TakesOver()
r, model = run(['press 2', 'done "sent"'], io, click_always(io))
check(r.status == "paused", "B10: a click of the user's own outside the card still pauses")

# the card took the keyboard (frame 1); it comes back (frame 0): a key line goes on
io = CardIO()
r, model = run(['key Return', 'done "sent"'], io, click_always(io, k=1, click=False))
check(r.status == "done" and [a.get("keys") for a in io.acts] == ["Return"]
      and "while the user was deciding" not in "\n".join(u for _s, u in model.prompts),
      "B10: after «Don't ask again» the keyboard is back in the window: the step is done (%s)" % r.status)
# AUD-F kept: a dialog that came during the card still stops the step
io = CardIO()
r, model = run(['key Return', 'done "ok"'], io, click_always(io, k=2, click=False))
check(io.acts == [] and "while the user was deciding" in model.prompts[1][1],
      "B10: a dialog that came during the card (it has the keyboard): not done, the model looks again")
io = CardIO(give_back=False)
r, model = run(['key Return', 'done "ok"'], io, click_always(io, k=1, click=False))
check(io.acts == [] and "while the user was deciding" in model.prompts[1][1],
      "B10: the keyboard did not come back to the window: not done (nothing is assumed)")
check(C.still_fits(C.parse_line("key Return"), CHAT, DIALOG)[1] == "another element has the keyboard"
      and C.still_fits(C.parse_line("key Return"), CHAT, CHAT)[1] == "",
      "B10: still_fits is unchanged (a key goes to the same focused element only)")

# ================================================================ B10, the window in front after the card
from intelligence import reading  # noqa: E402
from intelligence.agent import state as AS  # noqa: E402

FIREFOX = {"address": "0xa1", "class": "firefox", "title": "Form", "pid": 100, "focusHistoryID": 1,
           "size": [800, 600], "workspace": {"id": 1}}
# ZETA's card, still on the screen a moment after the click; GTK may give a
# dialog of its own the program's name as class, not ZETA's application id
CARD = {"address": "0xc0", "class": "zeta-core", "title": "Confirm action", "pid": os.getpid(),
        "focusHistoryID": 0, "size": [420, 200], "workspace": {"id": 1}}
reading._visible_workspaces, AS.windows = (lambda: {1}), (lambda: [CARD, FIREFOX])
check((IO._target_window() or {}).get("address") == "0xa1",
      "B10: the look after the card never sees ZETA's own card as the window in front")
AS.windows = lambda: [dict(CARD, pid=4242), FIREFOX]
check((IO._target_window() or {}).get("address") == "0xc0",
      "B10: a window of another program in front is still seen (a dialog that came during the card)")

# ================================================================ B10, computer_io.answering
STATE = {"active": "0xa1", "own": False, "last": "0xa1", "focused": [], "cursor": (5, 5)}


def fake_active():
    return STATE["active"]


def fake_focus(address):
    STATE["focused"].append(address)
    STATE["active"], STATE["own"] = address, False
    return True


IO._active_address = fake_active
IO._own_in_front = lambda: STATE["own"]
IO._focus = fake_focus
IO._target_window = lambda: {"address": STATE["last"]}
IO._cursor = lambda: STATE["cursor"]


class FakeSession:
    def __init__(self):
        self.watch = IO.Watch()


def card(session, window, during):
    """The card is shown: during() is what happens meanwhile."""
    with IO.answering(session, window):
        during()


def taken_by_card():
    STATE.update(active="0xc0", own=True)        # ZETA's card has the keyboard


def answering_checks():
    s = FakeSession()
    STATE.update(active="0xa1", own=False, last="0xa1", focused=[])
    card(s, {"address": "0xa1"}, lambda: (taken_by_card(), s.watch.event("click", time.monotonic()),
                                          s.watch.cursor_at((400, 300), time.monotonic())))
    check(not s.watch.taken(), "answering: the clicks and pointer moves that answer the card are not taking over")
    check(STATE["focused"] == ["0xa1"] and STATE["active"] == "0xa1",
          "answering: the window had the keyboard before the card: it gets it back")
    check(s.watch.event("click", time.monotonic() + 1.0) == "took" and s.watch.taken(),
          "answering: after the card (and its short grace) a click of the user's own takes over again")
    seen = []
    s2 = FakeSession()
    with IO.answering(s2, {"address": "0xa1"}):
        s2.watch.event("esc", time.monotonic())
        seen.append(s2.watch.event("esc", time.monotonic()))
    check(seen == ["stop"], "answering: Esc twice during the card still stops")

    STATE.update(active="0xa1", own=False, last="0xa1", focused=[])
    card(FakeSession(), {"address": "0xa1"}, lambda: STATE.update(active="0xb2", own=False, last="0xb2"))
    check(STATE["focused"] == [], "answering: the user went to another app: the keyboard stays there")
    STATE.update(active="0xa1", own=False, last="0xa1", focused=[])
    card(FakeSession(), {"address": "0xa1"}, lambda: (STATE.update(last="0xd1"), taken_by_card()))
    check(STATE["focused"] == [], "answering: a dialog came up in front during the card: the look must see it, "
          "no keyboard given back")
    STATE.update(active="0xc0", own=True, last="0xa1", focused=[])
    card(FakeSession(), {"address": "0xa1"}, lambda: None)
    check(STATE["focused"] == [], "answering: the window did not have the keyboard before the card: nothing moves")
    STATE.update(active="0xa1", own=False, last="0xa1", focused=[])
    card(None, {"address": "0xa1"}, taken_by_card)
    check(STATE["focused"] == ["0xa1"], "answering: also without a session (an instant command)")


if hasattr(IO, "answering"):
    answering_checks()
else:
    check(False, "answering: computer_io has no answering()")

# ================================================================ B7
for_user = getattr(C, "for_user", lambda text: text)    # (the code before the fix has none)
check(for_user("Press the Send button (number 16).") == "Press the Send button.",
      "B7: «(number 16)» is not shown")
check(for_user(CASES["it_step"]) == CASES["it_step_shown"], "B7: «(num 16)» is not shown")
check(for_user('Type the name in #4, then press "Send" (#6)') == 'Type the name in, then press "Send"',
      "B7: «#4» and «(#6)» are not shown")
check(for_user("Set the size to 16 (pt), colour #FF0000") == "Set the size to 16 (pt), colour #FF0000",
      "B7: other numbers and colours stay")
card_text = CC.card("send it", ["Click on the Name field (number 3)", "Press the Send button (num 16)"], "drive")
check("(number 3)" not in card_text and "(num 16)" not in card_text
      and "2. Press the Send button" in card_text, "B7: the plan card shows no element numbers")
model = Model(['say "Now the Send button (number 16)"\npress 2', 'done "I pressed Send (number 16)"'])
lines = []
io = CardIO()
r = C.run("send it", model, io, settings={"mode": "background"}, log=lambda x: None, sleep=lambda s: None,
          locked=lambda: False, confirm=lambda card, money: True, on_step=lines.append)
check("Now the Send button" in lines and not any("16" in ln for ln in lines) and r.message == "I pressed Send",
      "B7: say and done show no element numbers (%r, %r)" % (lines, r.message))
io = CardIO()
C.run("show it", Model(['point #2 "Send (number 16)"', 'done "ok"']), io, settings={"mode": "guide"},
      log=lambda x: None, sleep=lambda s: None, locked=lambda: False)
check([a.get("text") for a in io.acts] == ["Send"], "B7: an ink label on the screen shows no element number")
check(any("(number 16)" in u for _s, u in model.prompts[1:]),
      "B7: the model still reads its own words with the numbers")
check("repeat 1 step," in CC.card("x", [], "drive", learned=1) and "repeat 3 steps," in CC.card("x", [], "drive", learned=3),
      "B7: the learned-routine card says «1 step», «3 steps»")
check(agent.plan_card([("use_computer", {})], said=["a"], shown=[None], ask=False).startswith("A plan of 1 step:"),
      "B7: the plan card says «A plan of 1 step»")

# ================================================================ B6
lines = []
io = CardIO()
r = C.run("send it", Model(['note "the form"\nwait 1\npress 1\npress 2', 'done "ok"']), io,
          settings={"mode": "background"}, log=lambda x: None, sleep=lambda s: None, locked=lambda: False,
          confirm=lambda card, money: True, on_step=lines.append)
numbered = [ln for ln in lines if ln[:1] in "✓✗•→"]
check([ln.split(".", 1)[0][2:] for ln in numbered] == ["1", "2"],
      "B6: the step lines the user reads are numbered 1, 2 (%r)" % numbered)
state = C.run("x", Model(['press 1\nask "Which?"']), CardIO(), settings={"mode": "background"},
              log=lambda x: None, sleep=lambda s: None, locked=lambda: False).state
lines = []
r = C.run("x", Model(['press 1', 'done "ok"']), CardIO(), settings={"mode": "background"}, log=lambda x: None,
          sleep=lambda s: None, locked=lambda: False, resume=state, answer="A", on_step=lines.append)
check(state.get("shown") == 1 and lines and lines[0].startswith("✓ 2."),
      "B6: a session that goes on after a question goes on with the numbers (%r)" % lines)
asked = []
C.plan("turn on the night light", lambda s, u, i: asked.append(u) or "1. Open Settings", "English")
check("no Start button" in asked[0] and "Windows key" in asked[0] and "Only the steps the goal asks for" in asked[0],
      "B6: the planner is told this is not Windows and to plan only what the goal asks")
check(asked[0].startswith("List the steps"), "B6: the plan prompt still starts the same (computer-bench tells it apart)")

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
