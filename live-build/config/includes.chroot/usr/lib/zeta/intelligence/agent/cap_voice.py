# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA capability: ZETA's own voice, changed by voice.

  voice_settings(speed?, volume?, voice?, gender?)
        «speak more slowly», «faster», «speak more softly» (the voice's own
        volume, not the system's), «change your voice», «use Marco's
        voice», «use a male voice»

The same preferences the Settings › AI › Voice rows write
(intelligence/speech.py: ~/.config/zeta/speech.json): three speeds, four
voice volumes (25-100 % of the system volume) and one voice per language,
among the voices installed. The change applies from the next reply, so the
answer itself is already said with it. Undo restores the previous value
(refused when it was changed again). Words: i18n-data/voice_prefs.json.
"""
from __future__ import annotations

import re

from i18n import language, speaking_language, tr
from i18n_data import load

from .capabilities import Outcome, capabilities

_W = load("voice_prefs")
_R = {k: re.compile(_W[k]) for k in ("slower", "faster", "normal_speed", "softer", "louder", "voice_volume",
                                      "change", "named", "gender")}
_MALE = set(_W["male"])
_FEMALE = set(_W["female"])
_NOT_NAMES = set(_W["not_names"])
SPEEDS = ("slow", "normal", "fast")
LANGUAGES = ("it", "en")


def _speech():
    from .. import speech
    return speech


def understand(t: str):
    """("voice_settings", arguments) for these sentences; None otherwise.
    `t` as understanding.py gives it (lowercase, no accents)."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    if _R["slower"].fullmatch(t):
        return "voice_settings", {"speed": "slower"}
    if _R["faster"].fullmatch(t):
        return "voice_settings", {"speed": "faster"}
    if _R["normal_speed"].fullmatch(t):
        return "voice_settings", {"speed": "normal"}
    if _R["softer"].fullmatch(t):
        return "voice_settings", {"volume": "softer"}
    if _R["louder"].fullmatch(t):
        return "voice_settings", {"volume": "louder"}
    m = _R["voice_volume"].fullmatch(t)
    if m:
        return "voice_settings", {"volume": str(int(m.group("level") or m.group("level2")))}
    m = _R["gender"].fullmatch(t)
    if m:
        g = next(v for v in m.groups() if v)
        return "voice_settings", {"gender": "male" if g in _MALE else "female"}
    if _R["change"].fullmatch(t):
        return "voice_settings", {"voice": "next"}
    m = _R["named"].fullmatch(t)
    if m:
        name = next(v for v in m.groups() if v)
        if name not in _NOT_NAMES:
            return "voice_settings", {"voice": name}
    return None


# ================================================================ voices
def _lang() -> str:
    lang = speaking_language() or language()
    return lang if lang in LANGUAGES else "en"


def voice_name(voice: str) -> str:
    """The name a voice is called by: «Marco», «Sara», «Michael»."""
    return _speech().voice_label(voice).split(" · ")[0]


def gender_of(voice: str) -> str:
    """"male", "female" or "": Kokoro voices say it in their id (af_heart,
    im_nicola), Kitten voices in their slot (it_IT-m1-kitten)."""
    cfg = _speech()._voice_config(voice)
    kokoro = str((cfg.get("kokoro") or {}).get("voice") or "")
    if len(kokoro) > 2 and kokoro[2] == "_" and kokoro[1] in "fm":
        return "female" if kokoro[1] == "f" else "male"
    parts = voice.split("-")
    if len(parts) >= 3 and re.fullmatch(r"[fm]\d*", parts[1]):
        return "female" if parts[1].startswith("f") else "male"
    return ""


def _find_named(name: str):
    """(language, voice) of the installed voice with that name, the
    current language first; (None, None) when there is none."""
    sp = _speech()
    order = [_lang()] + [x for x in LANGUAGES if x != _lang()]
    for lang in order:
        for v in sp.installed_voices(lang):
            if voice_name(v).lower() == name.lower():
                return lang, v
    return None, None


def check_voice(left) -> str | None:
    """cap_undo's check "voice_pref": None while the preference still has
    the value the change left."""
    left = left or {}
    if _current(left.get("key"), left.get("lang")) == left.get("value"):
        return None
    return tr("the voice setting was changed again after that")


def _current(key, lang=None):
    sp = _speech()
    if key == "speed":
        return sp.speed()
    if key == "volume":
        return sp.volume()
    if key == "voice":
        return sp.chosen_voice(lang or _lang())
    return None


def _speed_word(s: str) -> str:
    return {"slow": tr("slow"), "normal": tr("normal"), "fast": tr("fast")}.get(s, s)


def _done(key: str, old, new, lang: str, text: str) -> Outcome:
    label = {"speed": tr("Speaking speed back to {value}"), "volume": tr("Voice volume back to {value}%"),
             "voice": tr("Back to the voice {value}")}[key]
    shown = _speed_word(old) if key == "speed" else voice_name(old) if key == "voice" else old
    return Outcome(True, text, {"undo": {"capability": "voice_settings",
                                         "arguments": {"restore": {"key": key, "value": old, "lang": lang}},
                                         "check": "voice_pref", "left": {"key": key, "value": new, "lang": lang},
                                         "label": label.format(value=shown)}})


def _not_saved(e) -> Outcome:
    return Outcome(False, tr("Choice not saved: {error}").format(error=e))


# ================================================================ capability
@capabilities("voice_settings", "Changes ZETA's own voice: speaking speed (slower, faster, normal), its "
                                "volume (softer, louder, 25-100), another voice, a voice by name, or a male "
                                "or female voice. Not the system volume.",
              {"speed": "slower, faster or normal (optional)", "volume": "softer, louder or 25-100 (optional)",
               "voice": "next, or a voice's name (optional)", "gender": "male or female (optional)"})
def voice_settings(args):
    sp = _speech()
    lang = _lang()
    restore = args.get("restore")
    try:
        if isinstance(restore, dict):
            return _restore(sp, restore)
        if args.get("speed"):
            return _speed(sp, str(args["speed"]).lower(), lang)
        if args.get("volume"):
            return _volume(sp, str(args["volume"]).lower(), lang)
        if args.get("gender"):
            return _gender(sp, str(args["gender"]).lower(), lang)
        if args.get("voice"):
            return _voice(sp, str(args["voice"]).strip(), lang)
    except (OSError, ValueError) as e:
        return _not_saved(e)
    return Outcome(False, tr("What should I change in my voice? The speed, the volume or the voice."))


def _restore(sp, r: dict) -> Outcome:
    key, value, lang = r.get("key"), r.get("value"), r.get("lang") or _lang()
    if key == "speed" and value in SPEEDS:
        sp.set_speed(value)
    elif key == "volume" and value in sp.VOLUMES:
        sp.set_volume(int(value))
    elif key == "voice" and value in sp.installed_voices(lang):
        sp.set_voice(lang, value)
    else:
        return Outcome(False, tr("I can't put that voice setting back."))
    if _current(key, lang) != value:
        return Outcome(False, tr("I can't put that voice setting back."))
    return Outcome(True, tr("My voice is back as it was."))


def _speed(sp, want: str, lang: str) -> Outcome:
    old = sp.speed()
    i = SPEEDS.index(old)
    new = {"slower": SPEEDS[max(0, i - 1)], "faster": SPEEDS[min(2, i + 1)]}.get(want, want)
    if new not in SPEEDS:
        return Outcome(False, tr("I can speak slowly, normally or fast."))
    if new == old:
        if want == "slower":
            return Outcome(True, tr("I'm already speaking as slowly as I can."))
        if want == "faster":
            return Outcome(True, tr("I'm already speaking as fast as I can."))
        return Outcome(True, tr("I'm already speaking at that speed."))
    sp.set_speed(new)
    if sp.speed() != new:
        return Outcome(False, tr("The speed didn't change."))
    text = {"slow": tr("All right, I'll speak more slowly."), "normal": tr("All right, back to my normal speed."),
            "fast": tr("All right, I'll speak faster.")}[new]
    return _done("speed", old, new, lang, text)


def _volume(sp, want: str, lang: str) -> Outcome:
    levels = list(sp.VOLUMES)
    old = sp.volume()
    i = levels.index(old) if old in levels else len(levels) - 1
    if want == "softer":
        new = levels[max(0, i - 1)]
    elif want == "louder":
        new = levels[min(len(levels) - 1, i + 1)]
    else:
        try:
            n = int(want)
        except ValueError:
            return Outcome(False, tr("Tell me a level from 25 to 100."))
        new = min(levels, key=lambda v: abs(v - n))
    if new == old:
        if want == "softer":
            return Outcome(True, tr("My voice is already at its lowest ({level}%). To lower everything, "
                                    "say “lower the volume”.").format(level=old))
        if want == "louder":
            return Outcome(True, tr("My voice is already at its loudest. To raise everything, "
                                    "say “raise the volume”."))
        return Outcome(True, tr("My voice is already at {level}%.").format(level=old))
    sp.set_volume(new)
    if sp.volume() != new:
        return Outcome(False, tr("The voice volume didn't change."))
    return _done("volume", old, new, lang, tr("My voice is now at {level}% of the system volume (it was {old}%).").format(
        level=new, old=old))


def _set_voice(sp, lang: str, new: str) -> Outcome:
    old = sp.chosen_voice(lang)
    if new == old:
        return Outcome(True, tr("I'm already using the voice {name}.").format(name=voice_name(new)))
    sp.set_voice(lang, new)
    if sp.chosen_voice(lang) != new:
        return Outcome(False, tr("The voice didn't change."))
    return _done("voice", old, new, lang, tr("Now I speak with the voice {name}. How do I sound?").format(
        name=voice_name(new)))


def _voice(sp, want: str, lang: str) -> Outcome:
    if want.lower() == "next":
        voices = sp.installed_voices(lang)
        if len(voices) < 2:
            return Outcome(False, tr("I have only one voice in this language."))
        current = sp.chosen_voice(lang)
        i = voices.index(current) if current in voices else -1
        return _set_voice(sp, lang, voices[(i + 1) % len(voices)])
    found_lang, voice = _find_named(want)
    if voice is None:
        names = ", ".join(voice_name(v) for v in sp.installed_voices(lang))
        if names:
            return Outcome(False, tr("I don't have a voice called {name}. The voices I have: {list}.").format(
                name=want.capitalize(), list=names))
        return Outcome(False, tr("I don't have a voice called {name}.").format(name=want.capitalize()))
    return _set_voice(sp, found_lang, voice)


def _gender(sp, want: str, lang: str) -> Outcome:
    want = "male" if want.startswith("m") else "female"
    voices = sp.installed_voices(lang)
    current = sp.chosen_voice(lang)
    if current and gender_of(current) == want:
        return Outcome(True, tr("I'm already using a male voice ({name}).").format(name=voice_name(current))
                       if want == "male" else
                       tr("I'm already using a female voice ({name}).").format(name=voice_name(current)))
    match = [v for v in voices if gender_of(v) == want]
    # the same engine as the voice in use first (Kokoro with Kokoro)
    engine = (current or "").rsplit("-", 1)[-1]
    match.sort(key=lambda v: v.rsplit("-", 1)[-1] != engine)
    if not match:
        return Outcome(False, tr("I don't have a male voice in this language.") if want == "male" else
                       tr("I don't have a female voice in this language."))
    return _set_voice(sp, lang, match[0])


def _register_check() -> None:
    from . import cap_undo
    cap_undo._CHECKS["voice_pref"] = check_voice


_register_check()
