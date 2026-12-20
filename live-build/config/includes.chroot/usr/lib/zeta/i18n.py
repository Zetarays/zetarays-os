# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS translations (gettext domain "zetarays").

The source text in the code is English. A language with a complete catalog
in /usr/share/locale/<lang>/LC_MESSAGES/zetarays.mo is shown in that
language; every other language falls back to English, never to a mix.

Use tr() (not _: many modules use _ as a throwaway variable):

    from i18n import tr, ntr
    label = tr("Open file location")
    toast = tr("Removed {name}").format(name=app.name)
    count = ntr("{n} file", "{n} files", n).format(n=n)
    state = trc("wifi network", "Saved")   # same English, different translation
    speed = fmt_number(3.8)                 # "3,8" in Italian, "3.8" in English

gettext reads LANGUAGE, LC_ALL, LC_MESSAGES and LANG, like every other
program of the system, so ZETA follows the language chosen in Settings or in
the installer.
"""
import contextlib
import contextvars
import gettext
import os

DOMAIN = "zetarays"
LOCALEDIR = "/usr/share/locale"

_catalog = gettext.translation(DOMAIN, LOCALEDIR, fallback=True)

# ZETA answers a question in the language it was asked in, even when that is
# not the system language: inside `speaking(lang)` the texts of this thread
# (and of its asyncio tasks) use that language's catalog.
_override = contextvars.ContextVar("zeta_speaking", default=None)
_catalogs = {}


def _current():
    lang = _override.get()
    if lang is None:
        return _catalog
    if lang not in _catalogs:
        _catalogs[lang] = (gettext.NullTranslations() if lang == "en" else
                           gettext.translation(DOMAIN, LOCALEDIR, languages=[lang], fallback=True))
    return _catalogs[lang]


@contextlib.contextmanager
def speaking(lang):
    """Translate into `lang` ("it", "en"...) inside the block; None = the
    system language."""
    token = _override.set(lang)
    try:
        yield
    finally:
        _override.reset(token)


def speaking_language():
    """The language set by the enclosing `speaking()` (None = system): a
    worker thread passes it on to the code that builds its texts in the
    interface thread."""
    return _override.get()


def tr(text):
    return _current().gettext(text)


def ntr(singular, plural, n):
    return _current().ngettext(singular, plural, n)


def trc(context, text):
    """tr() for a word whose translation depends on what it describes
    ("Open" a file vs an "Open" Wi-Fi network)."""
    return _current().pgettext(context, text)


def _locale_codes():
    """The languages asked for, in order ("it_IT", "cs"), read like gettext
    does: the first of LANGUAGE, LC_ALL, LC_MESSAGES, LANG that is set."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "")
        for code in value.split(":"):
            code = code.split(".")[0].split("@")[0]
            if code and code not in ("C", "POSIX"):
                yield code
        if value:
            return


def language():
    """Two-letter code of the language ZETA is shown in ("en" when the
    chosen language has no ZETA catalog)."""
    for code in _locale_codes():
        base = code.split("_")[0]
        if base == "en":
            return "en"
        if gettext.find(DOMAIN, LOCALEDIR, languages=[code]):
            return base
    return "en"


# English names of the 35 system languages of Language & Region
# (/usr/share/zeta/languages.json), for the model's instructions, which are
# English. Traditional Chinese has its own code: its script differs.
LANGUAGE_NAMES = {
    "en": "English", "it": "Italian", "fr": "French", "de": "German", "es": "Spanish",
    "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "ru": "Russian", "uk": "Ukrainian",
    "cs": "Czech", "sk": "Slovak", "hu": "Hungarian", "ro": "Romanian", "bg": "Bulgarian",
    "el": "Greek", "tr": "Turkish", "sv": "Swedish", "nb": "Norwegian", "da": "Danish",
    "fi": "Finnish", "hr": "Croatian", "sl": "Slovenian", "sr": "Serbian", "he": "Hebrew",
    "ar": "Arabic", "fa": "Persian", "hi": "Hindi", "bn": "Bengali", "ja": "Japanese",
    "ko": "Korean", "zh": "Chinese", "zh-TW": "Traditional Chinese"}


def language_code(code):
    """The key of LANGUAGE_NAMES for a locale, a language code or an English
    name ("zh_TW.UTF-8" and "zh-tw" give "zh-TW", "nb_NO" and "no" give "nb",
    "Czech" gives "cs"); "" when it is not one of the system languages."""
    code = (code or "").strip()
    for key, name in LANGUAGE_NAMES.items():
        if code.lower() == name.lower():
            return key
    code = code.split(".")[0].split("@")[0].replace("-", "_")
    base, _sep, region = code.partition("_")
    base = {"no": "nb"}.get(base.lower(), base.lower())
    if base == "zh" and region.upper() in ("TW", "HK", "MO", "HANT"):
        return "zh-TW"
    return base if base in LANGUAGE_NAMES else ""


def system_language():
    """The language chosen for the system, also when ZETA has no catalog for
    it ("cs" on a Czech system, where ZETA itself is in English): what a
    translation is made into. "en" when none of the system languages is set."""
    for code in _locale_codes():
        key = language_code(code)
        if key:
            return key
    return "en"


# languages that write 3,8 rather than 3.8
_DECIMAL_COMMA = frozenset(("it", "fr", "de", "es", "pt", "nl", "pl", "ru", "uk", "cs", "sk", "hu",
                            "ro", "bg", "el", "tr", "sv", "nb", "da", "fi", "hr", "sl", "sr", "ca",
                            "id", "vi"))


def decimal_mark() -> str:
    """"," or ".": the decimal separator of the language the text is
    written in (the enclosing speaking(), else the language ZETA is shown in)."""
    return "," if (_override.get() or language()) in _DECIMAL_COMMA else "."


def fmt_number(x, digits=1):
    """`x` with `digits` decimals and decimal_mark(): "3.8" in English,
    "3,8" in Italian."""
    text = "%.*f" % (max(0, int(digits)), float(x))
    return text.replace(".", decimal_mark())


def minutes_label(n: int) -> str:
    """A delay in minutes as words: «Never» for 0, whole hours as hours
    (Settings › Power and ZETA's answers about the idle times)."""
    if n == 0:
        return tr("Never")
    if n >= 60 and n % 60 == 0:
        return ntr("{n} hour", "{n} hours", n // 60).format(n=n // 60)
    return ntr("{n} minute", "{n} minutes", n).format(n=n)


def and_list(names) -> str:
    """«Firefox», «Firefox and Mail», «Firefox, Mail and Files»; empty names
    are left out."""
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return tr("{first} and {last}").format(first=", ".join(names[:-1]), last=names[-1])
