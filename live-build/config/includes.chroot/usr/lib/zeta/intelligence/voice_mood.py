# SPDX-License-Identifier: GPL-3.0-or-later
"""The mood in ZETA's voice (5.0).

happy: a little higher and quicker. sad: lower, slower and softer. calm
(something to look at, a security warning): slightly slower and lower, no
softer. The voice reads neutral otherwise.

Where the mood comes from:
  * the action a question ran (agent.last_action): a failure is sad, an
    outcome that says "mood": "happy" or "worried" is happy or calm;
  * the words of the reply (i18n-data/moods.json): «I'm sorry...»,
    «Perfect!»... A mood found in the words lasts until other words change it.

Who applies it: zeta-kokoro (Kokoro and Kitten voices) through a control line
(CONTROL + "M " + mood) before the text it colors. The model reads at
speed * SPEED[mood] / PITCH[mood] and the samples are then stretched by
PITCH[mood] (shape()): the pitch moves, the pace ends where SPEED says, and it
costs one linear interpolation per sentence. Piper cannot change its pace
while it reads: its voice stays neutral. espeak-ng (the last resort) takes
the pitch and speed of a whole reading.
"""
from __future__ import annotations

import re
import unicodedata

MOODS = ("happy", "sad", "calm")
# pitch factor (> 1 higher), pace factor (> 1 quicker), loudness factor
PITCH = {"happy": 1.045, "sad": 0.955, "calm": 0.975}
SPEED = {"happy": 1.04, "sad": 0.91, "calm": 0.95}
GAIN = {"happy": 1.0, "sad": 0.82, "calm": 1.0}
# espeak-ng: pitch (0-99, ZETA's default 42) and a factor on words per minute
ESPEAK_PITCH = {"happy": 52, "sad": 34, "calm": 38}

_words = None


def _patterns():
    global _words
    if _words is None:
        try:
            from i18n_data import load
            w = load("moods")
            _words = [("sad", re.compile(w["sad"])), ("happy", re.compile(w["happy"]))]
        except Exception:  # noqa: BLE001 - no words: the voice stays neutral
            _words = []
    return _words


def _normal(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower().replace("’", "'")


# where a mood word may stand: the start, or after a sentence mark or a
# comma (an opening quote or bracket is skipped); never after a colon or at
# the start of a list item («Tenses: perfect, imperfect», «- Perfect for
# breakfast»)
_STARTS = re.compile(r"(?:^|[.!?…;,]\s+|\n)[\s«“\"(]*")
_LIST = re.compile(r"\s*(?:[-*•]|\d+[.)])\s")
# the start found right after a list number («1. Perfetto, ...»): its «. »
# is not the end of a sentence
_ITEM = re.compile(r"\s*(?:[-*•]|\d+[.)])\s*[«“\"(]*")


def of_text(text: str) -> str | None:
    """The mood the words of a piece of reply carry, or None."""
    t = _normal(text)
    if not t.strip():
        return None
    starts = [m.end() for m in _STARTS.finditer(t)
              if not _LIST.match(t, m.start() + (1 if t[m.start():m.start() + 1] == "\n" else 0))
              and not _ITEM.fullmatch(t, t.rfind("\n", 0, m.end()) + 1, m.end())]
    for mood, pattern in _patterns():
        if any(pattern.match(t, i) for i in starts):
            return mood
    return None


def of_action(done: dict | None) -> str | None:
    """The mood of an action's outcome (agent.last_action()), or None."""
    if not done:
        return None
    mood = done.get("mood")
    if mood == "neutral":                 # the user said no: nothing went wrong
        return None
    if mood == "worried":
        return "calm"
    if mood in MOODS:
        return mood
    if not done.get("ok", True):
        return "sad"
    return None


def valid(mood: str | None) -> str | None:
    return mood if mood in MOODS else None


def model_speed(speed: float, mood: str | None) -> float:
    """The speed to give the model so that, once shaped, the pace is speed * SPEED."""
    if mood not in MOODS:
        return speed
    return min(2.0, max(0.5, speed * SPEED[mood] / PITCH[mood]))


def shape(np, audio, mood: str | None):
    """The samples with the mood's pitch and loudness (see the module doc)."""
    if mood not in MOODS or audio is None or audio.size < 2:
        return audio
    p, gain = PITCH[mood], GAIN[mood]
    n = int(audio.size / p)
    if n < 2:
        return audio
    out = np.interp(np.arange(n, dtype=np.float32) * p,
                    np.arange(audio.size, dtype=np.float32), audio)
    return (out * gain).astype(np.float32)
