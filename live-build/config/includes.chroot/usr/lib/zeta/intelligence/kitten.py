# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence — Kitten, the other natural voices (four Italian
ones, two female and two male, and some English ones).

Kitten TTS 2 Mini by KittenML (Apache-2.0) is a neural speech model of 82M
parameters for 16 languages; ZETA runs its int8 ONNX export on the processor
with Debian's onnxruntime, like Kokoro (kokoro.py), and the same helper
process reads it aloud (/usr/libexec/zeta-kokoro --engine kitten).

What happens to the text follows the kittenml package (kittenml/kittentts2_tiny:
model.py, frontend/__init__.py, frontend/phonemize_v2.py, frontend/espeak.py,
the last one taken from misaki by hexgrad), which reproduces how the model was
trained; only what ZETA needs is rewritten here, with Debian packages only:

- Italian (and the other espeak languages): espeak-ng phonemes with stress
  marks and punctuation kept, affricates written with a tie bar and then
  turned into single symbols (t͡s -> ʦ, d͡ʒ -> ʤ...), language flags such as
  "(en)" removed, the "v2" folding table, symbols the model does not know
  dropped.
- English: kittenml uses a lexicon and a small neural model for the words it
  does not know (files ZETA does not ship); here every word goes through
  misaki's espeak-ng fallback instead, the path kittenml itself takes for
  unknown words. The result is close, not identical (see docs/AI.md).
- Tokens: 0, the phonemes, the end token 10, 0. The voice style is the row of
  the voice pack for that many tokens. The start pause and the end token's
  frames are cut, 5 ms fades (kittenml's _chunk).

The splitting into sentences and pieces, the pauses and the 16-bit output are
kokoro.py's, so the two engines speak through the same protocol.
"""
from __future__ import annotations

import ctypes
import json
import os
import re

from . import kokoro

MODEL_DIR = "/usr/share/zeta/voices/kitten"
MODEL = os.path.join(MODEL_DIR, "kitten_tts_2_mini.onnx")
VOCAB = os.path.join(MODEL_DIR, "vocab.json")
SAMPLE_RATE = 24000
MAX_PHONEMES = 350          # kittenml's MAX_PHON: longer phoneme strings are cut
END_TOKEN = 10
LANGUAGES = ("it", "en")    # the voice packs ZETA ships (voices_<language>.npz)
# the espeak-ng voice of each language (kittenml phonemize_v1.ESPEAK_VOICE)
ESPEAK_VOICE = {"it": "it", "en": "en-us", "es": "es", "de": "de", "fr": "fr-fr",
                "pt": "pt-br", "ru": "ru"}

sentences = kokoro.sentences
to_pcm16 = kokoro.to_pcm16


def voices_file(language: str) -> str:
    return os.path.join(MODEL_DIR, "voices_%s.npz" % language)


def available(language: str = "it") -> bool:
    """True when the model, the voice pack of `language`, onnxruntime, numpy
    and espeak-ng are all present."""
    import importlib.util
    import ctypes.util
    return (all(os.path.isfile(p) for p in (MODEL, VOCAB, voices_file(language)))
            and importlib.util.find_spec("onnxruntime") is not None
            and importlib.util.find_spec("numpy") is not None
            and _espeak_path() is not None)


_ESPEAK = []


def _espeak_path():
    """find_library runs «ldconfig -p» each time: asked once per process
    (it is asked for every voice, on the window's own thread)."""
    if not _ESPEAK:
        import ctypes.util
        _ESPEAK.append(ctypes.util.find_library("espeak-ng"))
    return _ESPEAK[0]


def split_phonemes(phonemes: str, limit: int = MAX_PHONEMES) -> list[str]:
    return kokoro.split_phonemes(phonemes, limit)


# --- text to phonemes ---------------------------------------------------------
_TIE = "͡"
# misaki EspeakG2P.e2m: tied pairs that are one symbol in the model's vocabulary
_E2M = sorted({
    "a^ɪ": "I", "a^ʊ": "W", "d^z": "ʣ", "d^ʒ": "ʤ", "e^ɪ": "A", "o^ʊ": "O",
    "ə^ʊ": "Q", "s^s": "S", "t^s": "ʦ", "t^ʃ": "ʧ", "ɔ^ɪ": "Y"}.items())
# misaki EspeakFallback.E2M (English), longest first
_E2M_EN = sorted({
    "ʔˌn̩": "ʔn", "ʔn̩": "ʔn", "a^ɪ": "I", "a^ʊ": "W", "d^ʒ": "ʤ",
    "e^ɪ": "A", "e": "A", "t^ʃ": "ʧ", "ɔ^ɪ": "Y", "ə^l": "ᵊl", "ʲo": "jo", "ʲə": "jə",
    "ʲ": "", "ɚ": "əɹ", "r": "ɹ", "x": "k", "ç": "k", "ɐ": "ə", "ɬ": "l",
    "̃": ""}.items(), key=lambda kv: -len(kv[0]))
# kittenml phonemize_v1.FOLD + phonemize_v2.FOLD_EXTRA
_FOLD = {
    "̪": "", "̩": "", "̍": "", "̯": "", "ɭ": "l", "ɫ": "l",
    "ɵ": "ø", "ε": "ɛ",
    "\u0005": "", "\u0006": "", "\u0007": "", "\u0008": "",
    "{": "", "}": "", "[": "", "]": "", "¿": "", "¡": "", " ": " ",
    " ": " ", "\t": " ", "«": "", "»": "", "‘": "", "’": "",
    "'": "", "~": "", "·": "", "#": "", "g": "ɡ",
}
_FOLD_EXTRA = {k: _FOLD[k] for k in (" ", "\t", "«", "»", "‘", "’",
                                     "'", "~", "·", "#", "g")}
_FLAGS = re.compile(r"\(.+?\)")


def text_to_phonemes_tied(espeak: "kokoro.Espeak", text: str) -> str:
    """espeak-ng's IPA with a tie bar inside multi-letter phonemes instead of
    "_" between all phonemes (phonemizer's tie=True)."""
    ptr = ctypes.pointer(ctypes.c_char_p(text.encode("utf-8")))
    mode = 0x02 | 0x80 | ord(_TIE) << 8
    out = []
    while ptr.contents.value is not None:
        ph = espeak._ttp(ptr, 1, mode)        # 1: UTF-8 input
        if ph:
            out.append(ph.decode("utf-8"))
    return " ".join(out)


def clean_line(raw: str) -> str:
    """phonemizer's post-processing of one chunk with tie="^" and the
    language flags removed: words followed by a space."""
    line = raw.strip().replace("\n", " ").replace("  ", " ")
    line = re.sub(r"_+", "_", line).replace("_ ", " ")
    line = _FLAGS.sub("", line)
    if not line:
        return ""
    return "".join(w.strip().replace(_TIE, "^") + " " for w in line.split(" "))


def espeak_phonemes(raw_chunks, text: str) -> str:
    """phonemizer with punctuation kept: `raw_chunks(list of text chunks)`
    gives espeak's output of each chunk."""
    lines = [ln for ln in text.strip("\n").split("\n") if ln.strip()]
    out = []
    for line in lines:
        chunks, marks = kokoro._preserve(line)
        out += kokoro._restore([clean_line(r) for r in raw_chunks(chunks)], marks)
    return "\n".join(out)


def fixup_other(ps: str) -> str:
    """misaki EspeakG2P after phonemizer, then the v1 + v2 folding."""
    ps = ps.strip()
    for old, new in _E2M:
        ps = ps.replace(old, new)
    ps = ps.replace("^", "").replace("-", "")
    ps = ps.replace("«", "(").replace("»", ")")
    for old, new in _FOLD.items():
        ps = ps.replace(old, new)
    return ps


def fixup_english(ps: str) -> str:
    """misaki EspeakFallback (American) on espeak's output, then the v2 folding."""
    ps = ps.strip()
    for old, new in _E2M_EN:
        ps = ps.replace(old, new)
    ps = re.sub("(\\S)̩", "ᵊ\\1", ps).replace("̩", "")
    ps = ps.replace("o^ʊ", "O").replace("ɜːɹ", "ɜɹ").replace("ɜː", "ɜɹ")
    ps = ps.replace("ɪə", "iə").replace("ː", "")
    ps = ps.replace("o", "ɔ").replace("ɾ", "T").replace("ʔ", "t").replace("^", "")
    for old, new in _FOLD_EXTRA.items():
        ps = ps.replace(old, new)
    return ps


def prepare_text(text: str) -> str:
    """misaki EspeakG2P: angle quotes become curly ones, brackets become
    angle quotes (kept as punctuation, then turned back)."""
    return (text.replace("«", "“").replace("»", "”")
            .replace("(", "«").replace(")", "»"))


def phonemize(espeak: "kokoro.Espeak", text: str, language: str, vocab: dict) -> str:
    """The phonemes of `text` that the model knows."""
    if language == "en":
        ps = fixup_english(espeak_phonemes(
            lambda chunks: [text_to_phonemes_tied(espeak, c) for c in chunks], text))
        vocab = {k: v for k, v in vocab.items() if k != "ʉ"}      # the v1 symbols
    else:
        ps = fixup_other(espeak_phonemes(
            lambda chunks: [text_to_phonemes_tied(espeak, c) for c in chunks], prepare_text(text)))
    return "".join(c for c in ps if c in vocab).strip()


def tokens(phonemes: str, vocab: dict) -> list[int]:
    """kittenml _tokens: brackets read as commas, unknown symbols dropped."""
    ids = []
    for ch in phonemes:
        if ch in vocab:
            ids.append(vocab[ch])
        elif ch in "()":
            ids.append(vocab[","])
    return [0] + ids + [END_TOKEN, 0]


def style_row(pack, n_tokens: int):
    """The style of a piece of n_tokens tokens (pads and end token included)."""
    return pack[min(n_tokens - 1, pack.shape[0] - 1)][None]


def trim(np, wav, dur, keep_start: bool = False):
    """kittenml _chunk: the start pause (unless keep_start) and the end
    token's frames are cut, then 5 ms fades at both ends."""
    w = np.clip(np.asarray(wav, dtype=np.float32).ravel(), -1, 1)
    dur = np.asarray(dur).ravel()
    if dur.size == 0 or w.size == 0:
        return w
    total = int(dur.sum())
    spf = max(1, round(len(w) / max(total, 1)))      # samples per duration frame
    lead = 0 if keep_start else max(0, int(dur[0]) - 1) * spf
    trail = max(0, int(dur[-1]) - 1) * spf
    if lead + trail + spf < len(w):
        w = w[lead: len(w) - trail] if trail else w[lead:]
    w = np.ascontiguousarray(w).copy()
    f = min(120, len(w) // 8)
    if f:
        w[:f] *= np.linspace(0, 1, f, dtype=np.float32)
        w[-f:] *= np.linspace(1, 0, f, dtype=np.float32)
    return w


def voice_key(voice: str) -> str:
    """Voice packs are stored under the lowercase first name."""
    return (voice or "").strip().lower()


# --- phonemes to audio --------------------------------------------------------
class Synth:
    """The loaded model with one voice; same interface as kokoro.Synth, the
    second argument being the language ("it", "en") instead of espeak's voice."""

    def __init__(self, voice: str, language: str, threads: int = 0):
        import numpy as np
        import onnxruntime as rt
        self.np = np
        opts = rt.SessionOptions()
        opts.log_severity_level = 3
        if threads and threads > 0:
            opts.intra_op_num_threads = int(threads)
            opts.inter_op_num_threads = 1
        self.sess = rt.InferenceSession(MODEL, sess_options=opts,
                                        providers=["CPUExecutionProvider"])
        with open(VOCAB, encoding="utf-8") as f:
            self.vocab = json.load(f)
        self._packs: dict = {}
        self.espeak = None
        self.pack = None
        self.language = None
        self._voices = (None, None)
        self.set_voice(voice, language)

    def _load_pack(self, language: str) -> dict:
        if language not in self._packs:
            path = voices_file(language)
            if not os.path.isfile(path):
                raise RuntimeError("Kitten has no voices for %r" % language)
            with self.np.load(path) as z:
                self._packs[language] = {k: z[k].astype(self.np.float32) for k in z.files}
        return self._packs[language]

    def set_voice(self, voice: str, language: str) -> None:
        language = (language or "it").split("_")[0].split("-")[0]
        if (voice, language) == self._voices:
            return
        packs = self._load_pack(language)
        key = voice_key(voice)
        if key not in packs:
            raise RuntimeError("Kitten has no voice %r for %r" % (voice, language))
        espeak_voice = ESPEAK_VOICE.get(language, language)
        if self.espeak is None:
            self.espeak = kokoro.Espeak(espeak_voice)
        elif language != self.language:
            self.espeak.set_voice(espeak_voice)
        self.pack = packs[key]
        self.language = language
        self._voices = (voice, language)

    def phonemes(self, text: str) -> str:
        return phonemize(self.espeak, text, self.language, self.vocab)

    def audio(self, phonemes: str, speed: float = 1.0):
        """float32 samples for phonemes within MAX_PHONEMES."""
        np = self.np
        if not phonemes:
            return np.zeros(0, dtype=np.float32)
        tok = tokens(phonemes, self.vocab)
        wav, dur = self.sess.run(None, {
            "input_ids": np.array([tok], dtype=np.int64),
            "style": np.asarray(style_row(self.pack, len(tok)), dtype=np.float32),
            "speed": np.array([speed], dtype=np.float32)})[:2]
        return trim(np, wav, dur)
