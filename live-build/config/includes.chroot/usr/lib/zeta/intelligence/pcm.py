# SPDX-License-Identifier: GPL-3.0-or-later
"""The raw audio ZETA listens to (6.0): 16 kHz mono 16-bit, read in chunks
of 0.1 s from pw-record. One copy of the format, of the level that gates
the recognizer and of the recorder command, for the microphone
(voice.py), the wake word (wake.py) and live captions (captions.py).
"""
from __future__ import annotations

import array
import shutil

RATE = 16000
CHUNK = 3200                 # 0.1 s of 16-bit mono audio


def level(data: bytes) -> int:
    """Average absolute level of 16-bit audio (0 = silence)."""
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if not samples:
        return 0
    return sum(map(abs, samples)) // len(samples)


def spa_props(props: dict) -> str:
    """PipeWire stream properties as one SPA dictionary for pw-record -P."""
    return "{ %s }" % " ".join('%s = "%s"' % kv for kv in props.items())


def pw_record(props: str, target: str | None = None) -> list | None:
    """pw-record writing raw audio of this format to stdout (no WAV header:
    the recognizer would hear it as noise), with the stream properties
    `props` (what the bar and Settings › Privacy show) and an optional
    source to record from. None without pw-record."""
    if not shutil.which("pw-record"):
        return None
    return (["pw-record", "--raw", "--rate=%d" % RATE, "--channels=1", "--format=s16", "-P", props]
            + (["--target", target] if target else []) + ["-"])
