# SPDX-License-Identifier: GPL-3.0-or-later
"""The ZETA screen (5.0): what is shown, and when (pure: no GTK, tested).

The window (usr/local/bin/zeta-core) and its full-screen view
(core/zeta_mode.py) ask this module every decision that does not need a
widget: which light the pyramid shows for a state of the conversation,
the words under "ZETA", what the network and microphone chips say, how big
the answer is written, which columns fit the screen, and the list of what
ZETA did (the journal of intelligence/agent/journal.py, which may be
missing: then the list is simply empty).
"""
import datetime
import os
from collections import namedtuple

from i18n import tr

# ------------------------------------------------------------------ states
# The pyramid knows four states (core/presence.py). The voice conversation
# (intelligence/conversation.py) and the microphone button
# (voice.Recognizer) use their own names.
PRESENCE_STATES = ("idle", "listening", "processing", "replying")
_CONVERSATION = {"idle": "idle", "listening": "listening",
                 "thinking": "processing", "speaking": "replying"}
_RECOGNIZER = {"idle": "listening", "listening": "listening", "processing": "processing"}


def presence_state(conversation_state: str) -> str:
    """A state of the voice conversation as a state of the pyramid."""
    return _CONVERSATION.get(conversation_state, "idle")


def recognizer_state(state: str) -> str:
    """A state of the microphone button (voice.Recognizer.listen's
    on_state) as a state of the pyramid: waiting for the first word is
    already listening."""
    return _RECOGNIZER.get(state, "idle")


def status_text(state: str) -> str:
    """The words under "ZETA" in ZETA mode."""
    if state == "listening":
        return tr("I'm listening")
    if state == "processing":
        return tr("Thinking")
    if state == "replying":
        return tr("Replying")
    return tr("Here whenever you want")


# ------------------------------------------------------------------- chips
NETWORK_HOLD = 1.5        # seconds the online chip stays at least (a quick lookup must be seen)


def network_chip(site, used=None):
    """(text, kind) of the network chip: kind "local" (green dot) when
    nothing is leaving the computer, "online" while a source is looked up
    on the internet (`site` is its host name, from Assistant.on_network).
    `used`: the site the answer on screen was looked up on; the chip names
    it until the next question (it said "no internet" under an answer from
    Wikidata, FX-SRC/FX-UI 19 Dec)."""
    site, used = (site or "").strip(), (used or "").strip()
    if site:
        return tr("Searching the internet: {site}").format(site=site), "online"
    if used:
        return tr("Looked up on the internet: {site}").format(site=used), "online"
    return tr("Everything on your computer, no internet"), "local"


def network_chip_short(site, used=None):
    """The same chip in the compact window, where there is less room."""
    site, used = (site or "").strip(), (used or "").strip()
    if site:
        return tr("Searching the internet: {site}").format(site=site), "online"
    if used:
        return tr("From the internet: {site}").format(site=used), "online"
    return tr("On your computer, no internet"), "local"


def mic_on(talking: bool, talk_state: str, duplex: bool, recording: bool) -> bool:
    """Is ZETA's own microphone open? The microphone button while it
    records; a conversation while it listens, and while she speaks when the
    person may talk over her (echo canceller on: the microphone stays open)."""
    if recording:
        return True
    if not talking:
        return False
    if talk_state == "listening":
        return True
    return bool(duplex) and talk_state == "speaking"


# -------------------------------------------------------------------- text
def clip(text: str, limit: int) -> str:
    """One line, at most `limit` characters, cut at a word."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,.;:") + "…"


def you_said(text: str, limit: int = 140) -> str:
    """The pill with the person's last sentence ("" hides it)."""
    text = clip(text, limit)
    return tr("You: “{text}”").format(text=text) if text else ""


def answer_size(text: str) -> str:
    """How large ZETA's answer is written: a short one big, as in the
    reference picture; a long one smaller, so it does not need scrolling
    too soon."""
    n = len((text or "").strip())
    if n <= 160:
        return "large"
    if n <= 420:
        return "medium"
    return "small"


# ------------------------------------------------------------------ layout
Layout = namedtuple("Layout", "columns column_width pyramid_height compact")

COLUMN_WIDTH = 380        # each side column, on large screens
COLUMN_NARROW = 320       # each side column, from 1366 pixels up
SIDE_MARGIN = 44
CENTER_MIN = 600          # the answer in large type needs at least this


def layout(width: int, height: int) -> Layout:
    """What fits in ZETA mode on a screen of this size.

    `columns`: the two side columns ("What ZETA opened", "What ZETA is
    doing") are shown only when they leave the middle free for the answer.
    `pyramid_height`: the pyramid takes about half of the height, less on
    short screens so the answer and the field below still fit. `compact`:
    small screens (1024x768 virtual machines) get smaller type."""
    width, height = max(1, int(width)), max(1, int(height))
    col = COLUMN_WIDTH if width >= 1800 else COLUMN_NARROW
    columns = width >= 2 * (col + SIDE_MARGIN) + CENTER_MIN
    share = 0.48 if height >= 900 else (0.42 if height >= 700 else 0.34)
    pyramid = int(max(160, min(height * share, 720)))
    return Layout(columns, col, pyramid, width < 1280 or height < 800)


def stage_heights(height: int, lay: Layout, asking: bool):
    """(face place, answer at most, question text at most) in ZETA mode.

    A question that needs a click (confirm an action, search the web) goes
    under the answer. On a 1280x800 or 1366x768 screen the face, the answer
    and the question did not fit together: Cancel/Allow and the field went
    below the screen (FX-UI, 19 Dec). While a question is open the face
    gets small and the answer and the question text scroll, so the buttons
    and the field stay on the screen."""
    height = max(1, int(height))
    if not asking:
        return lay.pyramid_height, max(120, int(height * 0.24)), max(120, int(height * 0.24))
    return (int(max(56, min(height * 0.09, 160))), int(max(72, height * 0.12)),
            int(max(90, height * 0.22)))


def side_visible(columns: bool, has_items: bool) -> bool:
    """A side column is shown when it fits and has something in it."""
    return bool(columns and has_items)


# ----------------------------------------------------- what ZETA is doing
Action = namedtuple("Action", "id title ok can_undo undo_label")


def journal():
    """intelligence.agent.journal, or None when it is not there (it is a
    separate part of 5.0: the screen must work without it). None too while
    ZETA's guest mode is on: the owner's list and its Undo stay hidden."""
    try:
        from intelligence import guest
        if guest.active():
            return None
        from intelligence.agent import journal as module
    except Exception:  # noqa: BLE001 - missing or broken: no list, never a crash
        return None
    if not callable(getattr(module, "recent", None)):
        return None
    return module


def _epoch(value):
    """An entry's time as seconds since the epoch (it may be a number, an
    ISO 8601 text or a datetime)."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime.datetime):
        return value.timestamp()
    if isinstance(value, str):
        try:
            return datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def actions_since(since: float, limit: int = 8, module=None):
    """The latest actions of this session, newest first, as Action rows.
    An empty list when the journal is missing or cannot be read."""
    module = module if module is not None else journal()
    if module is None:
        return []
    try:
        try:
            entries = module.recent(limit=limit, since=since)
        except TypeError:
            # a journal that wants its own kind of time: filter here
            entries = module.recent(limit=max(limit, 50))
        entries = list(entries or [])
    except Exception:  # noqa: BLE001 - a broken journal must not break the screen
        return []
    rows = []
    for n, e in enumerate(entries):
        when = _epoch(getattr(e, "time", None))
        if since and when is not None and when < since - 1:
            continue
        title = str(getattr(e, "title", "") or "").strip()
        if not title:
            continue
        label = getattr(e, "undo_label", None)
        rows.append(((when if when is not None else 0.0), n,
                     Action(getattr(e, "id", None), clip(title, 70),
                            bool(getattr(e, "ok", True)),
                            bool(label) and getattr(e, "id", None) is not None,
                            str(label) if label else None)))
    # newest first, whatever order the journal gave (same time: its order)
    rows.sort(key=lambda r: (-r[0], r[1]))
    return [r[2] for r in rows[:limit]]


def undo(entry_id, module=None):
    """Undo one action: (ok, message to show)."""
    module = module if module is not None else journal()
    if module is None or not callable(getattr(module, "undo", None)):
        return False, tr("I can't undo it: the list of what I did is not available.")
    try:
        outcome = module.undo(entry_id)
    except Exception as e:  # noqa: BLE001
        return False, tr("I couldn't undo it: {error}").format(error=e)
    return bool(getattr(outcome, "ok", False)), str(getattr(outcome, "message", "") or "")


# ------------------------------------------------------ what ZETA opened
def place_of(path: str, home: str | None = None) -> str:
    """Where a file or folder is, as the person would say it: the folder
    that contains it, with the home folder written as ~."""
    home = (home or os.path.expanduser("~")).rstrip("/")
    parent = os.path.dirname(os.path.normpath(path)) or "/"
    if parent == home:
        return "~"
    if home and parent.startswith(home + "/"):
        return "~/" + parent[len(home) + 1:]
    return parent
