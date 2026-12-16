# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capabilities: screen recording by voice (zeta-screenshot does the work).

  start_screen_recording    «start a screen recording», «record the screen»:
                            the screen under the pointer, with the audio
                            choice of the screenshot toolbar
  stop_screen_recording     «stop the recording»

zeta-screenshot record is a toggle, so the state is read first: «start» while
a recording runs never stops it. The recording indicator and the privacy pill
show that the screen is being recorded. understand() holds the local rule;
the words are language data (i18n-data/record.json).
"""
from __future__ import annotations

import json
import os
import re

from i18n import tr
from i18n_data import load

from . import state as S
from .capabilities import Outcome, capabilities

_W = load("record")
_START = re.compile(_W["start"])
_STOP = re.compile(_W["stop"])
TOOL = "zeta-screenshot"


def understand(t: str):
    """(capability, {}) for these sentences; None otherwise. `t` as
    understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _STOP.fullmatch(t):
        return "stop_screen_recording", {}
    if _START.fullmatch(t):
        return "start_screen_recording", {}
    return None


def _status() -> dict:
    rc, out, _err = S.run([TOOL, "status"], timeout=5)
    try:
        st = json.loads(out) if rc == 0 and out else {}
    except ValueError:
        st = {}
    return st if isinstance(st, dict) else {}


def _short(path: str) -> str:
    return (path or "").replace(S.HOME, "~", 1)


@capabilities("start_screen_recording", "Starts recording the screen to a video (Videos folder).", {})
def start_screen_recording(args):
    if _status().get("recording"):
        return Outcome(True, tr("The screen is already being recorded. Say “stop the recording” to end it."),
                       {"already": True})
    rc, _out, err = S.run([TOOL, "record", "screen"], timeout=15)
    if rc != 0:
        return Outcome(False, tr("I couldn't start the screen recording: {error}").format(
            error=err or tr("error")))
    if not S.wait(lambda: bool(_status().get("recording")), 5):
        return Outcome(False, tr("I asked to record the screen, but the recording did not start."))
    return Outcome(True, tr("I'm recording the screen. Say “stop the recording” when you're done."))


@capabilities("stop_screen_recording", "Stops the screen recording and saves the video.", {})
def stop_screen_recording(args):
    st = _status()
    if not st.get("recording"):
        return Outcome(True, tr("No screen recording is running."), {"already": True})
    rc, _out, err = S.run([TOOL, "record-stop"], timeout=30)
    if rc != 0:
        return Outcome(False, tr("I couldn't stop the screen recording: {error}").format(
            error=err or tr("error")))
    path = str(st.get("file") or "")
    if path and os.path.isfile(path):
        return Outcome(True, tr("Recording stopped and saved: {path}.").format(path=_short(path)), {"path": path})
    return Outcome(True, tr("Recording stopped."))
