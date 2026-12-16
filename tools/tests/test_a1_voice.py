#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ZETA's voice changed by voice (agent/cap_voice.py, 5.1):
speed one step slower or faster, the voice's own volume, the next voice, a
voice by name, a male or female voice, and Undo (refused when the value was
changed again).

intelligence/speech.py is replaced by a fake with the same functions and
the voices of the image (their description files are read from the tree:
Kokoro voices say male or female in their id, Kitten voices in their slot).

    python3 tools/tests/test_a1_voice.py
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = os.path.realpath(tempfile.mkdtemp(prefix="zeta-a1-voice-test-"))
os.environ["HOME"] = TMP
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LC_TIME"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"

from i18n import speaking  # noqa: E402
from intelligence.agent import capabilities as C  # noqa: E402,F401
from intelligence.agent import cap_undo  # noqa: E402
from intelligence.agent import cap_voice as V  # noqa: E402

VOICES_DIR = os.path.join(CHROOT, "usr", "share", "zeta", "voices")
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


class FakeSpeech:
    """The preference functions of intelligence/speech.py, in memory."""
    VOLUMES = (25, 50, 75, 100)
    DEFAULTS = {"it": "it_IT-sara-kokoro", "en": "en_US-heart-kokoro"}

    def __init__(self):
        self.prefs = {}
        self.names = sorted(f[:-10] for f in os.listdir(VOICES_DIR) if f.endswith(".onnx.json"))

    def _voice_config(self, name):
        try:
            with open(os.path.join(VOICES_DIR, name + ".onnx.json"), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            return {}

    def installed_voices(self, lang):
        names = [n for n in self.names if n.startswith(lang + "_")]
        return sorted(names, key=lambda n: (n != self.DEFAULTS.get(lang), n))

    def voice_label(self, name):
        parts = name.split("-")
        given = self._voice_config(name).get("name")
        return (given or parts[1]).capitalize() + " · " + parts[2]

    def chosen_voice(self, lang):
        v = self.prefs.get("voices", {}).get(lang)
        installed = self.installed_voices(lang)
        return v if v in installed else (installed[0] if installed else None)

    def set_voice(self, lang, name):
        self.prefs.setdefault("voices", {})[lang] = name

    def speed(self):
        return self.prefs.get("speed", "normal")

    def set_speed(self, value):
        if value not in ("slow", "normal", "fast"):
            raise ValueError(value)
        self.prefs["speed"] = value

    def volume(self):
        return self.prefs.get("volume", 100)

    def set_volume(self, value):
        if value not in self.VOLUMES:
            raise ValueError(value)
        self.prefs["volume"] = value


SP = FakeSpeech()
V._speech = lambda: SP

# genders and names, from the voices of the image
check("Sara is female", V.gender_of("it_IT-sara-kokoro") == "female")
check("Nicola is male", V.gender_of("it_IT-nicola-kokoro") == "male")
check("George is male", V.gender_of("en_GB-george-kokoro") == "male")
check("Kitten m1 is male", V.gender_of("it_IT-m1-kitten") == "male")
check("Kitten f2 is female", V.gender_of("it_IT-f2-kitten") == "female")
check("Kitten m1 is called Marco", V.voice_name("it_IT-m1-kitten") == "Marco")

# speed
es = V.voice_settings({"speed": "slower"})
check("slower", es.ok and SP.speed() == "slow", es.message)
u = es.data["undo"]
check("speed undo", u["arguments"] == {"restore": {"key": "speed", "value": "normal", "lang": "en"}} and
      u["check"] == "voice_pref" and u["left"]["value"] == "slow", str(u))
check("check registered", cap_undo._CHECKS.get("voice_pref") is V.check_voice)
check("check: still as left", V.check_voice(u["left"]) is None)
es = V.voice_settings({"speed": "slower"})
check("already the slowest", es.ok and "already" in es.message and "undo" not in es.data, es.message)
es = V.voice_settings(dict(u["arguments"]))
check("undo: normal again", es.ok and SP.speed() == "normal", es.message)
check("check: changed again", V.check_voice(u["left"]) is not None)
es = V.voice_settings({"speed": "faster"})
check("faster", es.ok and SP.speed() == "fast", es.message)

# the voice's own volume
es = V.voice_settings({"volume": "softer"})
check("softer: 100 -> 75", es.ok and SP.volume() == 75 and "75%" in es.message, es.message)
es = V.voice_settings({"volume": "louder"})
check("louder: back to 100", es.ok and SP.volume() == 100, es.message)
es = V.voice_settings({"volume": "louder"})
check("already the loudest", es.ok and "already" in es.message, es.message)
es = V.voice_settings({"volume": "40"})
check("a level: the nearest step", es.ok and SP.volume() == 50, es.message)

# which voice, in the language ZETA is answering in
with speaking("it"):
    es = V.voice_settings({"voice": "next"})
    check("next Italian voice", es.ok and SP.chosen_voice("it") == "it_IT-f1-kitten", es.message)
    es = V.voice_settings({"voice": "Marco"})
    check("Marco's voice", es.ok and SP.chosen_voice("it") == "it_IT-m1-kitten" and "Marco" in es.message, es.message)
    u = es.data["undo"]
    check("voice undo: the voice before", u["arguments"]["restore"] == {"key": "voice", "value": "it_IT-f1-kitten",
                                                                         "lang": "it"}, str(u))
    es = V.voice_settings({"voice": "Gandalf"})
    check("unknown name: the list", not es.ok and "Gandalf" in es.message and "Marco" in es.message, es.message)
    SP.set_voice("it", "it_IT-sara-kokoro")
    es = V.voice_settings({"gender": "male"})
    check("a male voice: Kokoro first, as Sara", es.ok and SP.chosen_voice("it") == "it_IT-nicola-kokoro", es.message)
    es = V.voice_settings({"gender": "male"})
    check("already male", es.ok and "already" in es.message, es.message)
with speaking("en"):
    es = V.voice_settings({"voice": "michael"})
    check("an English voice by name", es.ok and SP.chosen_voice("en") == "en_US-michael-kokoro", es.message)
    es = V.voice_settings({"gender": "female"})
    check("a female English voice", es.ok and SP.chosen_voice("en") == "en_US-heart-kokoro", es.message)

es = V.voice_settings({})
check("nothing to change: asked", not es.ok, es.message)
check("a voice of another language by name", V._find_named("Nicola") == ("it", "it_IT-nicola-kokoro"))

print("OK a1 voice: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
