# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's first start after installation (5.0): the steps, without GTK.

Once per user, at the first login of an installed system (not in the live
session, which keeps zeta-welcome), ZETA mode opens and ZETA introduces
herself, by voice and in writing, in the system language, in at most six
short steps:

  intro    her name and what she is: a program on this computer
  name     "What's your name?" (stored with memory.Memory.set_name)
  wifi     only without a connection: opens the network page
  town     only when looking online is on: the town for the weather
  memory   automatic memory on or off, explained in one sentence
  keys     Super + J talk, Super + D dictate, Super + C captions, Super + S search

Every step can be answered by voice, typed or with a click; "skip"
(Escape, a button) ends the whole welcome at any time, "next" passes one
step, "back" goes to the step before. Without a microphone or a voice it is
the same, in writing only.

This module is the step machine (Welcome) and the done marker. It does
nothing by itself: an answer returns the effects the window has to carry
out (save the name, open the network page, look up the town, turn the
automatic memory on or off). The window side is core/welcome_ui.py; the
words that answer a step are language data (i18n-data/welcome.json).

The marker is ~/.config/zeta/welcome-done; `zeta-core --welcome` replays
the welcome at any time.
"""
import json
import os
import re
import time

from i18n import tr
from i18n_data import load

MARKER = os.path.expanduser("~/.config/zeta/welcome-done")
STEPS = ("intro", "name", "wifi", "town", "memory", "keys")
TEXT_STEPS = ("name", "town")             # the answer is free text (a field)
YES_NO_STEPS = ("wifi", "memory")


# ------------------------------------------------------------------ marker
def done(path=None):
    """True once the welcome was shown to this user (finished or skipped)."""
    return os.path.exists(path or MARKER)


def mark_done(how, path=None, now=None):
    """Write the marker: how it ended ("finished", "skipped", "closed")."""
    path = path or MARKER
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"how": how, "time": int(now if now is not None else time.time())}, f)
    os.replace(tmp, path)


def live_session():
    """The live system (zeta-welcome is its welcome)."""
    return os.path.isdir("/run/live/medium")


def language_pending(now=None, marker="~/.config/zeta/language-choice",
                     flag="/etc/zeta/first-boot-language", window=180):
    """A ready-made system (OVA) opens Settings › Language & Region at the
    first login: the welcome waits for the next login, in the chosen
    language. True when zeta-session has just written its marker."""
    path = os.path.expanduser(marker)
    if not os.path.exists(flag):
        return False
    try:
        age = (now if now is not None else time.time()) - os.path.getmtime(path)
    except OSError:
        return False
    return 0 <= age < window


def should_run(path=None, live=None):
    """The first start: not in the live session, once per user."""
    if live is None:
        live = live_session()
    return not live and not done(path)


# ------------------------------------------------------------------- steps
def plan(connected, online, place_saved=False):
    """The steps for this computer: Wi-Fi only without a connection, the
    town only when looking online is on and no town is saved yet."""
    steps = []
    for step in STEPS:
        if step == "wifi" and connected:
            continue
        if step == "town" and (not online or place_saved):
            continue
        steps.append(step)
    return steps


# ------------------------------------------------------------------- words
_MARKS = re.compile(r"[,;:!?¡¿\"“”«»()…]")


def _clean(text):
    """One space between words, no punctuation but the apostrophe; the
    case kept ("McKay")."""
    text = _MARKS.sub(" ", (text or "").replace("’", "'"))
    return " ".join(text.split()).strip(" .-")


def norm(text):
    """_clean() in lower case: what the words of welcome.json are compared with."""
    return _clean(text).casefold()


def _words(key, lang):
    data = load("welcome").get(key, {})
    seen = []
    for code in (lang, "en"):            # English always works too
        for w in data.get(code, []):
            if w not in seen:
                seen.append(w)
    return seen


def said(text, key, lang):
    """Is the whole answer one of the words for `key` (skip, next, yes...)?"""
    t = norm(text)
    return bool(t) and t in (norm(w) for w in _words(key, lang))


def _pattern_value(text, key, lang):
    t = norm(text)
    for pattern in _words(key, lang):
        m = re.match(pattern, t)
        if m:
            return m.group(1).strip()
    return t


def name_from(text, lang):
    """The name in "my name is Alex", "call me Al", or a bare name;
    "" when it is not a name (memory.valid_name decides)."""
    from intelligence import memory
    value = _pattern_value(text, "name_patterns", lang)
    if not value:
        return ""
    # a bare name keeps the user's own capitals ("McKay"); norm() lowered it
    original = _clean(text)
    if original.casefold() == value:
        value = original
    return memory.valid_name(value)


def town_from(text, lang):
    """The town in "I live in Leeds", "in Turin", or a bare name."""
    value = _pattern_value(text, "town_patterns", lang)
    original = _clean(text)
    if value and original.casefold().endswith(value) and len(original.casefold()) == len(original):
        value = original[len(original) - len(value):]       # the user's capitals
    return value.strip()


# -------------------------------------------------------------- the machine
class Welcome:
    """The steps of the first start and where the user is.

    answer(text) takes what was said or typed, click(key) a button; both
    return a list of effects for the window, each a tuple:

      ("name", "Alex")   save the name
      ("wifi",)               open Settings › Wi-Fi & Network
      ("town", "Torino")      look up the town; then call town_found()
      ("memory", True)        automatic memory on (False: off)
      ("show",)               show and say the current step again
      ("end", "finished")     the welcome is over ("finished", "skipped")

    `note` is a short sentence to say before the step (an acknowledgment, or
    why the answer was not understood); `step` is "" once it is over.
    """

    def __init__(self, steps, lang="en", microphone=False, account_name=""):
        self.steps = list(steps) or ["intro"]
        self.lang = lang
        self.microphone = microphone
        self.account_name = account_name
        self.index = 0
        self.note = ""
        self.over = ""                       # "", "finished", "skipped"
        self.answers = {}                    # step -> what was chosen
        self.waiting = False                 # a town is being looked up

    # ----- where we are
    @property
    def step(self):
        return "" if self.over else self.steps[self.index]

    @property
    def number(self):
        return self.index + 1

    @property
    def count(self):
        return len(self.steps)

    def can_go_back(self):
        return not self.over and self.index > 0

    def takes_text(self):
        return self.step in TEXT_STEPS

    # ----- what is shown and said
    def text(self):
        """The step as written (the note first, when there is one)."""
        body = _step_text(self.step, self.microphone)
        return (self.note + " " + body).strip() if self.note else body

    def spoken(self):
        """The step as said: the same words, the keys read as words."""
        body = _step_text(self.step, self.microphone, spoken=True)
        return (self.note + " " + body).strip() if self.note else body

    def buttons(self):
        """[(key, label)] for this step, the main one first."""
        step = self.step
        if step == "wifi":
            return [("yes", tr("Open Wi-Fi Settings")), ("no", tr("Not Now"))]
        if step == "memory":
            return [("yes", tr("Yes, Remember")), ("no", tr("No"))]
        if step == "keys":
            return [("next", tr("Let's Start"))]
        if step in TEXT_STEPS:
            return [("next", tr("Next"))]
        if step == "intro":
            return [("next", tr("Next"))]
        return []

    def placeholder(self):
        if self.step == "name":
            return tr("Your name")
        if self.step == "town":
            return tr("Your town")
        return ""

    def prefill(self):
        """What the name field starts with: the account's first name."""
        return self.account_name if self.step == "name" else ""

    # ----- moving
    def _go(self, index, note=""):
        self.note = note
        self.waiting = False
        if index >= len(self.steps):
            return self._end("finished")
        self.index = max(0, index)
        return [("show",)]

    def _end(self, how):
        self.over = how
        self.waiting = False
        self.note = ""
        return [("end", how)]

    def next(self, note=""):
        return self._go(self.index + 1, note)

    def back(self):
        if not self.can_go_back():
            return [("show",)] if not self.over else []
        return self._go(self.index - 1)

    def skip(self):
        if self.over:
            return []
        return self._end("skipped")

    # ----- answers
    def click(self, key, value=""):
        """A button: next, back, skip, yes, no. `value` is the field's text
        for the name and town steps."""
        if self.over:
            return []
        if key == "skip":
            return self.skip()
        if key == "back":
            return self.back()
        step = self.step
        if step in TEXT_STEPS and key == "next":
            if (value or "").strip():
                return self._free_text(value, typed=True)
            return self.next()                 # an empty field passes the step
        if step in YES_NO_STEPS and key in ("yes", "no"):
            return self._yes_no(key == "yes")
        if key in ("next", "yes", "no"):
            return self.next()
        return []

    def answer(self, text):
        """What was said or typed while a step is shown."""
        if self.over or self.waiting:
            return []
        if not norm(text):
            return []
        lang = self.lang
        if said(text, "skip", lang):
            return self.skip()
        if said(text, "back", lang):
            return self.back()
        if said(text, "repeat", lang):
            self.note = ""
            return [("show",)]
        step = self.step
        if step in YES_NO_STEPS:
            if said(text, "yes", lang):
                return self._yes_no(True)
            if said(text, "no", lang):
                return self._yes_no(False)
            if said(text, "next", lang):
                return self.next()
            self.note = tr("Sorry, I didn't understand. Say “yes” or “no”, or click.")
            return [("show",)]
        if said(text, "next", lang) or (step in TEXT_STEPS and said(text, "no", lang)):
            return self.next()
        if step in TEXT_STEPS:
            return self._free_text(text, typed=False)
        # intro and keys: anything else said goes on
        return self.next()

    def _yes_no(self, yes):
        step = self.step
        self.answers[step] = yes
        if step == "wifi":
            return ([("wifi",)] if yes else []) + self.next()
        if step == "memory":
            note = (tr("Good: I'll remember them.") if yes else
                    tr("All right: I'll remember only what you ask me to."))
            return [("memory", yes)] + self.next(note)
        return self.next()

    def _free_text(self, text, typed):
        step = self.step
        if step == "name":
            name = name_from(text, self.lang)
            if not name:
                self.note = (tr("That doesn't look like a name to me. Write just your first name.") if typed
                             else tr("I didn't catch your name. Say it again, or write it."))
                return [("show",)]
            self.answers["name"] = name
            return [("name", name)] + self.next(tr("Nice to meet you, {name}.").format(name=name))
        if step == "town":
            town = town_from(text, self.lang)
            if not town:
                self.note = tr("Tell me just the name of the town, for example “Milan”.")
                return [("show",)]
            self.waiting = True
            self.answers["town"] = town
            return [("town", town)]
        return self.next()

    def town_found(self, ok, label="", problem="", offline=False):
        """The lookup of the town ended. ok: saved as `label`. Not found: the
        step stays, with the reason; offline: the step passes (the weather
        asks again the first time)."""
        if self.over or self.step != "town":
            return []
        self.waiting = False
        if ok:
            return self.next(tr("Got it: {place}.").format(place=label))
        if offline:
            return self.next(tr("I can't reach the internet now: I'll ask you again "
                                "the first time you want the weather."))
        self.note = problem or tr("I couldn't find that town.")
        return [("show",)]


def _step_text(step, microphone, spoken=False):
    if step == "intro":
        text = tr("Hi, I'm ZETA. I'm a program that runs here, on your computer: "
                  "what you tell me stays here. Let's get to know each other in a few short steps.")
        hint = (tr("Answer by voice or with a click. Say “skip” to skip everything.") if microphone
                else tr("Click “Skip” to skip everything."))
        return text + " " + hint
    if step == "name":
        return tr("What's your name?")
    if step == "wifi":
        return tr("You aren't connected to the internet. Do you want to connect to a Wi-Fi network now?")
    if step == "town":
        return tr("Which town do you live in? I'll use it for the weather: only the name of "
                  "the town is sent to look it up.")
    if step == "memory":
        return tr("Shall I remember by myself what you tell me about you, like the names of your "
                  "family or an allergy? It stays on this computer, and you can see or delete it "
                  "in Settings › AI.")
    if step == "keys":
        if spoken:
            return tr("Four keys to know: Super J to talk with me, Super D to dictate into any "
                      "window, Super C for captions of what the computer plays, Super S to search "
                      "for apps and files. I'm here whenever you want.")
        return tr("Four keys to know: Super + J to talk with me, Super + D to dictate into any "
                  "window, Super + C for captions of what the computer plays, Super + S to search "
                  "for apps and files. I'm here whenever you want.")
    return ""
