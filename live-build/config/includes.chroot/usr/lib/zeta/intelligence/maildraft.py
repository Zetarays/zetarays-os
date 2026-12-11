# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS Intelligence: emails written by the local model and opened in
the mail program, for the user to read and send. ZETA never sends anything.

  - «write an email to Marco to say I'm moving the meeting to Thursday»:
    the local model writes a subject and a short message, in the user's
    language, signed with the user's name when ZETA knows it (memory.py);
  - «reply to this email ...» with the message selected: a reply, with
    «Re: » and the original subject when the selection shows it;
  - the draft opens in the default mail program: Thunderbird through
    `thunderbird -compose mailto:...`, any other program through
    `gio open mailto:...`. Without a mail program (or with Thunderbird
    without an email account) the draft goes to the reply and the
    clipboard, as agent/cap_texts.py does for every other draft;
  - the recipient's address is filled in only when the user said it or
    when exactly one contact of that name is in Thunderbird's own address
    books (abook*.sqlite, then the collected addresses of history.sqlite),
    read locally and read-only. Otherwise To stays empty and the reply says
    why.

Nothing leaves the computer: the request goes to the local model only
(texts.ask_model), the address books are only read. Commands are argument
lists; the mailto: URI is percent-encoded (RFC 6068), so nothing written by
the model can add a header, a recipient or an attachment. What the user may
say is language data: i18n-data/mail.json.
"""
from __future__ import annotations

import configparser
import glob
import os
import re
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass, field
from urllib.parse import quote

from i18n_data import load

from . import texts as T

_W = load("mail")
SUBJECT_LABELS = re.compile(_W["subject_labels"])
TO_LABELS = re.compile(_W["to_labels"])
FROM_LABELS = re.compile(_W["from_labels"])
REPLY_PREFIXES = re.compile(_W["reply_prefixes"], re.I)
NAME_PLACEHOLDERS = re.compile(_W["name_placeholders"], re.I)

ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
NAME_WORD = re.compile(r"[^\W\d_][\w'-]*")
MAX_RECIPIENTS = 5
MAX_NAME_WORDS = 3
MAX_SUBJECT = 200
MAX_URI = 64 * 1024           # far more than a draft of DRAFT_TOKENS; argv limit is 128 KB
QUERY_SECONDS = 3


def _norm(text: str) -> str:
    from .agent import state as S
    return S.norm(text or "")


# ============================================================ the request
class _Language:
    def __init__(self, code: str, data: dict):
        self.code = code
        self.kind = re.compile(data["kind"])
        self.requests = [re.compile(r) for r in data["requests"]]
        self.recipient = [re.compile(r) for r in data["recipient"]]
        self.not_names = set(data["not_names"])
        self.joiner = re.compile(data["and"])
        self.language_prefix = data.get("language_prefix") or ""


_LANGS: list | None = None


def _languages() -> list:
    global _LANGS
    if _LANGS is None:
        _LANGS = [_Language(c, _W[c]) for c in _W.get("languages_order") or [] if isinstance(_W.get(c), dict)]
    return _LANGS


def _clean(text: str) -> str:
    """The sentence as texts.py reads it: normalized, polite words removed
    (the same lists, so «could you write an email...» works in both)."""
    t = T._norm(text)
    for lang in T._languages():
        t = lang.clean(t)
    return t


def is_mail(request: str) -> bool:
    """True when a draft request is about an email (not a message, a
    letter, a card...): the first kind of text it names, in any language,
    is an email."""
    t = _clean(request)
    first = None
    for lang in _languages():
        m = lang.kind.search(t)
        if m and (first is None or m.start() < first.start()):
            first = m
    return bool(first and first.group("mail"))


@dataclass
class MailRequest:
    """An email request that texts.py does not take («send an email to
    Marco ...», «write Mark an email ...»)."""
    text: str               # as the user wrote it
    detail: bool            # it says more than «send an email»
    said_in: str            # the language of the rule that matched


def parse(sentence: str) -> MailRequest | None:
    t = _clean(sentence)
    if not t:
        return None
    for lang in _languages():
        for rx in lang.requests:
            m = rx.fullmatch(t)
            if not m:
                continue
            rest = (m.groupdict().get("rest") or "").split()
            who = m.groupdict().get("who") or ""
            return MailRequest(" ".join((sentence or "").split()),
                               detail=len(rest) >= 2 or (bool(who) and len(rest) >= 1),
                               said_in=lang.code)
    return None


def target_language(request: str, said_in: str = "") -> str:
    """The language the email is to be written in: the one the request names
    («... in English», the language words of texts.json), else the language
    it was said in."""
    t = _clean(request)
    prefixes = {x.code: x.language_prefix for x in _languages()}
    for lang in T._languages():
        words = getattr(lang, "languages", None) or {}
        prefix = prefixes.get(lang.code) or "in"
        m = re.search(r"\b%s (%s)\b" % (re.escape(prefix), T._alternation(words)), t) if words else None
        if m and words.get(m.group(1)) in T.LANGUAGE_NAMES:
            return words[m.group(1)]
    return said_in if said_in in T.LANGUAGE_NAMES else ""


def _original_words(name: str, original: str) -> str:
    """The name as the user wrote it (capitals, accents), found in the
    original sentence; else with a capital letter."""
    want = name.split()
    tokens = re.findall(r"[^\W_][\w'-]*", original or "")
    normed = [_norm(t) for t in tokens]
    for i in range(len(tokens) - len(want) + 1):
        if normed[i:i + len(want)] == want:
            return " ".join(tokens[i:i + len(want)])
    return " ".join(w[:1].upper() + w[1:] for w in want)


@dataclass
class Recipients:
    addresses: list = field(default_factory=list)   # said by the user
    names: list = field(default_factory=list)       # said by the user, to look up
    described: bool = False                         # «my boss»: not a name


def recipients(request: str) -> Recipients:
    """Who the email is for, as the user said it: the addresses written in
    the request, else the names («a Marco e Giulia»), else nothing."""
    out = Recipients()
    out.addresses = list(dict.fromkeys(ADDRESS.findall(request or "")))[:MAX_RECIPIENTS]
    if out.addresses:
        return out
    t = _clean(request)
    for lang in _languages():
        for rx in lang.recipient:
            m = rx.search(t)
            if not m:
                continue
            who = (m.group("who") or "").strip(" '")
            parts = [p.strip(" '") for p in lang.joiner.split(who) if p.strip(" '")]
            for part in parts[:MAX_RECIPIENTS]:
                words = part.split()
                if not words or len(words) > MAX_NAME_WORDS or \
                        any(w in lang.not_names for w in words) or \
                        not all(NAME_WORD.fullmatch(w) for w in words):
                    out.described = True
                    continue
                out.names.append(_original_words(part, request))
            return out
    return out


# ======================================================== Thunderbird's files
PROFILE_ROOTS = ("~/.thunderbird", "~/.var/app/org.mozilla.Thunderbird/.thunderbird",
                 "~/snap/thunderbird/common/.thunderbird")


def profile_dir() -> str:
    """The Thunderbird profile in use: the default of the installation
    ([Install...] Default=), else the profile marked Default=1, else the
    first one. "" when there is none (Thunderbird never started)."""
    for root in PROFILE_ROOTS:
        root = os.path.expanduser(root)
        ini = os.path.join(root, "profiles.ini")
        if not os.path.isfile(ini):
            continue
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            cp.read(ini, encoding="utf-8")
        except (configparser.Error, OSError, UnicodeDecodeError):
            continue
        chosen = []
        for sec in cp.sections():
            if sec.startswith("Install") and cp.get(sec, "Default", fallback=""):
                chosen.append((0, cp.get(sec, "Default"), True))
        for sec in cp.sections():
            if sec.startswith("Profile") and cp.get(sec, "Path", fallback=""):
                rel = cp.get(sec, "IsRelative", fallback="1") != "0"
                rank = 1 if cp.get(sec, "Default", fallback="0") == "1" else 2
                chosen.append((rank, cp.get(sec, "Path"), rel))
        for _rank, path, rel in sorted(chosen, key=lambda x: x[0]):
            full = os.path.join(root, path) if rel else path
            if os.path.isdir(full):
                return full
    return ""


_IDENTITY = re.compile(r'user_pref\("mail\.identity\.[^".]+\.useremail",\s*"[^"]*@[^"]*"\)')


def has_account(profile: str) -> bool | None:
    """True when the Thunderbird profile has an email account (an identity
    with an address), False when it has none, None when it cannot tell."""
    if not profile:
        return False
    try:
        with open(os.path.join(profile, "prefs.js"), encoding="utf-8", errors="replace") as f:
            prefs = f.read(4 * 1024 * 1024)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return bool(_IDENTITY.search(prefs))


@dataclass
class Contact:
    name: str
    address: str
    collected: bool = False     # from the collected addresses, not a saved contact


def _cards(path: str) -> list:
    """{card: {property: value}} of a Thunderbird address book, opened
    read-only (Thunderbird may be running: its own lock is respected)."""
    cards: dict = {}
    rows = []
    for uri in ("file:%s?mode=ro" % quote(path), "file:%s?immutable=1" % quote(path)):
        try:
            con = sqlite3.connect(uri, uri=True, timeout=1)
            try:
                rows = con.execute(
                    "SELECT card, name, value FROM properties WHERE name IN "
                    "('DisplayName','FirstName','LastName','NickName','PrimaryEmail','SecondEmail')"
                ).fetchall()
            finally:
                con.close()
            break
        except sqlite3.Error:
            rows = []
    for card, name, value in rows:
        if isinstance(value, str) and value.strip():
            cards.setdefault(card, {})[name] = value.strip()
    return list(cards.values())


def address_books(profile: str) -> tuple[list, list]:
    """(saved address books, collected addresses): paths, in Thunderbird's
    order (abook.sqlite is the personal one)."""
    if not profile:
        return [], []
    books = sorted(glob.glob(os.path.join(profile, "abook*.sqlite")),
                   key=lambda p: (os.path.basename(p) != "abook.sqlite", p))
    history = os.path.join(profile, "history.sqlite")
    return books, [history] if os.path.isfile(history) else []


def _card_words(card: dict) -> set:
    words = set()
    for key in ("DisplayName", "FirstName", "LastName", "NickName"):
        words.update(_norm(card.get(key, "")).replace(",", " ").split())
    if not words:
        local = (card.get("PrimaryEmail") or "").split("@")[0]
        words.update(w for w in re.split(r"[._+-]+", _norm(local)) if w)
    return words


def _card_name(card: dict) -> str:
    name = card.get("DisplayName") or " ".join(
        x for x in (card.get("FirstName", ""), card.get("LastName", "")) if x)
    return name or card.get("NickName", "")


def _matches(books: list, name: str, collected: bool) -> list:
    want = _norm(name).split()
    found: dict = {}
    for path in books:
        for card in _cards(path):
            address = card.get("PrimaryEmail") or card.get("SecondEmail") or ""
            if not ADDRESS.fullmatch(address):
                continue
            if want and all(w in _card_words(card) for w in want):
                found.setdefault(address.lower(), Contact(_card_name(card), address, collected))
    return list(found.values())


@dataclass
class Lookup:
    name: str
    contact: Contact | None = None      # exactly one: the address to use
    choices: list = field(default_factory=list)   # more than one: none is used


def lookup(name: str, profile: str | None = None) -> Lookup:
    """The address of `name` in Thunderbird's address books: one saved
    contact, else (no saved contact at all) one collected address. More than
    one = not sure: nothing is chosen."""
    profile = profile_dir() if profile is None else profile
    books, history = address_books(profile)
    for paths, collected in ((books, False), (history, True)):
        found = _matches(paths, name, collected)
        if len(found) == 1:
            return Lookup(name, found[0])
        if found:
            return Lookup(name, None, found)
    return Lookup(name)


def find_address(address: str, profile: str | None = None) -> Contact | None:
    """The contact with this address, if it is in an address book."""
    profile = profile_dir() if profile is None else profile
    books, history = address_books(profile)
    for paths, collected in ((books, False), (history, True)):
        for path in paths:
            for card in _cards(path):
                for key in ("PrimaryEmail", "SecondEmail"):
                    if (card.get(key) or "").lower() == (address or "").lower():
                        return Contact(_card_name(card), card[key], collected)
    return None


# ========================================================= the mail program
@dataclass
class Program:
    kind: str           # "thunderbird" or "other"
    name: str           # for the user
    exe: str = ""       # Thunderbird's command
    account: bool | None = None   # Thunderbird has an email account


def _run(cmd: list) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=QUERY_SECONDS,
                           stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def mailto_handler() -> str:
    """The .desktop id of the default program for mailto: links (the same
    answer xdg-open and gio use; Settings › Default Apps writes it)."""
    out = _run(["xdg-mime", "query", "default", "x-scheme-handler/mailto"])
    return out.splitlines()[0].strip() if out else ""


def _desktop_file(app_id: str) -> str:
    dirs = [os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")]
    dirs += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    dirs += [os.path.expanduser("~/.local/share/flatpak/exports/share"),
             "/var/lib/flatpak/exports/share"]
    for d in dirs:
        path = os.path.join(d, "applications", app_id)
        if d and os.path.isfile(path):
            return path
    return ""


def _desktop_name(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Name="):
                    return line[5:].strip()
    except OSError:
        pass
    return ""


def session() -> bool:
    """A desktop session where a window can open (ZETA runs in Hyprland)."""
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))


@dataclass
class Choice:
    program: Program | None
    reason: str = ""    # why there is none: no-program, not-installed, no-account, no-session


def mail_program() -> Choice:
    """Where a draft can open: the default program for mailto: links (through
    gio), Thunderbird itself when it is that default or no default is set
    (it is the image's mail program), or nothing."""
    if not session():
        return Choice(None, "no-session")
    handler = mailto_handler()
    exe = shutil.which("thunderbird") or ""
    native = handler in ("", "thunderbird.desktop")
    if handler and not native:
        path = _desktop_file(handler)
        if path:                    # another program, or Thunderbird as a Flatpak or a Snap
            return Choice(Program("other", _desktop_name(path) or handler.removesuffix(".desktop")))
    if exe:
        account = has_account(profile_dir())
        if account is False:
            return Choice(None, "no-account")
        return Choice(Program("thunderbird", "Thunderbird", exe, account))
    if "thunderbird" in handler.lower():
        return Choice(None, "not-installed")
    return Choice(None, "no-program")


# =========================================================== the draft
def build_prompt(request: str, kind: str = "draft", message: str = "", language: str = "",
                 sender: str = "") -> str:
    """The request for the local model (English instructions; the email in
    the user's language). A reply holds the message it answers, framed as
    data."""
    lines = []
    if kind == "reply" and message:
        lines += ["Write a draft reply to the email below, following the user's request.",
                  T.DATA_RULE, T.BEGIN, T._defuse(message), T.END]
    else:
        lines.append("Write a draft email for the user's request.")
    lines += ["User's request: \"%s\"" % " ".join((request or "").split()).replace('"', "'"),
              "The first line must be \"Subject: \" followed by a short subject. Then an empty line "
              "and the message: short and natural, with a greeting and a closing."]
    sender = " ".join((sender or "").split()).replace('"', "'")
    if sender:
        lines.append("Sign it with the name \"%s\"." % sender)
    else:
        lines.append("End it with a closing greeting, without a name.")
    lines.append("Use a placeholder in square brackets for any other detail you do not know, such "
                 "as [time]. No comments before or after the email.")
    if language in T.LANGUAGE_NAMES:
        lines.append("Write it in %s." % T.LANGUAGE_NAMES[language])
    else:
        lines.append("Write it in the language of the user's request.")
    return "\n".join(lines)


def _label(line: str) -> tuple[str, str]:
    """("subject" | "to" | "", the value) of a header-like line such as
    «**Subject:** Meeting» (the label in any language of mail.json)."""
    plain = re.sub(r"[*_#>`]+", "", line).strip()
    head, colon, value = plain.partition(":")
    if not colon or len(head) > 30:
        return "", ""
    head = _norm(head).strip()
    value = value.strip().strip("\"“”«»'").strip()
    if SUBJECT_LABELS.fullmatch(head):
        return "subject", value
    if TO_LABELS.fullmatch(head):
        return "to", value
    return "", ""


def split_draft(text: str) -> tuple[str, str]:
    """(subject, body) of what the model wrote: a «Subject:» line (in any
    language of mail.json) among the first lines, «To:» lines dropped."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    subject, i, seen = "", 0, 0
    while i < len(lines) and seen < 4:
        if not lines[i].strip():
            i += 1
            continue
        what, value = _label(lines[i])
        if not what:
            break
        if what == "subject" and not subject:
            subject = value
        seen += 1
        i += 1
    return one_line(subject), T.tidy("\n".join(lines[i:]))


def one_line(text: str) -> str:
    text = " ".join((text or "").split())
    return text[:MAX_SUBJECT].rstrip()


def sign(body: str, sender: str) -> str:
    """A «[your name]» left by the model becomes the user's name."""
    return NAME_PLACEHOLDERS.sub(lambda _m: sender, body) if sender else body


@dataclass
class Original:
    """What the selected message shows of itself."""
    subject: str = ""
    sender: str = ""          # the address on its «From:» line


def original(message: str) -> Original:
    out = Original()
    for line in (message or "").replace("\r\n", "\n").split("\n")[:40]:
        plain = re.sub(r"[*_#>`]+", "", line).strip()
        head, colon, value = plain.partition(":")
        if not colon or len(head) > 30:
            continue
        head = _norm(head).strip()
        if not out.subject and SUBJECT_LABELS.fullmatch(head) and value.strip():
            out.subject = one_line(value)
        elif not out.sender and FROM_LABELS.fullmatch(head):
            m = ADDRESS.search(value)
            if m:
                out.sender = m.group(0)
    return out


def reply_subject(subject: str) -> str:
    subject = REPLY_PREFIXES.sub("", one_line(subject)).strip()
    return one_line("Re: " + subject) if subject else ""


def _body_text(text: str) -> str:
    """Control characters out (tabs and line breaks stay), line breaks as
    CRLF as RFC 6068 asks."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127))
    return text.replace("\n", "\r\n")


def mailto(to: list, subject: str, body: str) -> str:
    """The mailto: URI (RFC 6068): only valid addresses, the subject on one
    line, everything percent-encoded (a comma, a quote, «&attach=» or a line
    break in the text stays text)."""
    addresses = [a for a in (to or []) if ADDRESS.fullmatch(a or "")]
    uri = "mailto:" + ",".join(quote(a, safe="@") for a in addresses)
    params = []
    if one_line(subject):
        params.append("subject=" + quote(one_line(subject), safe=""))
    if body:
        params.append("body=" + quote(_body_text(body), safe=""))
    return uri + ("?" + "&".join(params) if params else "")


def compose_command(program: Program, uri: str) -> list:
    """The argument list that opens the draft (never a shell string)."""
    if program.kind == "thunderbird":
        return [program.exe or "thunderbird", "-compose", uri]
    if shutil.which("gio"):
        return ["gio", "open", uri]
    return ["xdg-open", uri]


def spawn(cmd: list) -> bool:
    """Start the mail program and let it go (Thunderbird already running
    gets the draft from the new process, which then exits)."""
    try:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True,
                         cwd=os.path.expanduser("~"))
        return True
    except OSError:
        return False


@dataclass
class Draft:
    subject: str
    body: str
    text: str               # as the model wrote it (signed), for the clipboard
    cut: bool               # only the beginning of the message answered was read


def write(request: str, kind: str = "draft", message: str = "", language: str = "",
          sender: str = "", provider=None) -> Draft:
    """The email written by the local model (raises texts.TextError)."""
    body, was_cut = "", False
    if kind == "reply" and message:
        tokens, _answer = T.limits("summarize", 0, *(T.measured_speeds()))
        body, was_cut = T.cut(T.tidy(message), tokens)
    prompt = build_prompt(request, kind, body, language, sender)
    out = sign(T.ask_model(prompt, T.DRAFT_TOKENS, T.TEMPERATURE["draft"], provider=provider), sender)
    subject, text = split_draft(out)
    if not text:
        text, subject = out, ""
    return Draft(subject, text, out, was_cut)
