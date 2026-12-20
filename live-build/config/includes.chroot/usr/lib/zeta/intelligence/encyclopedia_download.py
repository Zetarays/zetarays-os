# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the optional offline encyclopedia, its download (6.0).

A copy of Wikipedia in the ZIM format of the Kiwix project, kept on this
computer, lets ZETA answer questions about history, geography, science, art
and cinema from the article itself, also without internet
(intelligence/sources/encyclopedia.py reads it). It is optional and big, so
nothing is downloaded until the user clicks Download in Settings › AI ›
Offline Encyclopedia (ui/encyclopedia_group.py).

Editions offered: "mini" (the introduction and the key facts of every
article) and "nopic" (whole articles without pictures), in the system
language when Kiwix publishes it among EDITIONS, and in English. The
pictures of "maxi" are of no use to the model and make it more than twice
as large.

Where: ~/.cache/zeta/encyclopedia, for this user. Per user rather than in
/var/lib: the file can be downloaded straight to where it is read, with no
root helper and no copy (a system-wide copy would need twice the space of a
10 to 50 GB file while it is moved), it can be removed without a password,
and as re-downloadable data it belongs in the cache folder, which backups
(Déjà Dup) leave out.

One click starts /usr/libexec/zeta-encyclopedia LANG EDITION, detached; the
states are those of ZETA's brain (intelligence/brain.py: idle, downloading,
paused, installing, done, failed) in this folder's state.json, which the
Settings group follows with a file monitor. The worker:

  1. asks download.kiwix.org for the metalink of the newest file of that
     edition (a permanent address that leads to the dated file): its name,
     size and SHA-256;
  2. downloads the file from download.kiwix.org (which sends it on to a
     mirror near the user), resumed with an HTTP range where it stopped,
     never more than the announced size, and checks the SHA-256
     (model_store.download_blob, the code of the brain);
     both requests stay on https across redirects (system/https_only.py):
     a hop to plain http could hand over another SHA-256 and another file;
  3. gives it its name and deletes the older edition of the same language.

Only the edition's name is sent, with ZETA's User-Agent. Nothing runs when
no download was asked for.
"""
from __future__ import annotations

import os
import re
import shutil
import time
import urllib.error
import urllib.request

from i18n import fmt_number, tr
from system.https_only import open_url

from . import brain, model_store as store

STATE_DIR = os.path.expanduser("~/.cache/zeta/encyclopedia")
WORKER = "/usr/libexec/zeta-encyclopedia"
SITE = "https://download.kiwix.org/zim"
FLAVOURS = ("mini", "nopic")
# The size of each edition on download.kiwix.org in December 2026, shown
# before the click (the exact size comes from the metalink after it):
# Italian 2026-11, English mini 2026-09 and nopic 2026-06.
EDITIONS = {
    "it": {"mini": 3_536_006_530, "nopic": 10_747_890_290},
    "en": {"mini": 14_386_799_064, "nopic": 52_690_706_555},
}
MARGIN = 2_000_000_000            # bytes left free on the disk after the download
META_BYTES = 4 * 1024 * 1024      # a metalink lists one hash per 4 MiB: 0.7 MB for 52 GB
META_TIMEOUT = 30
MAX_SIZE = 200_000_000_000
_FILE = re.compile(r"^wikipedia_(?P<lang>%s)_all_(?P<flavour>%s)_(?P<date>\d{4}-\d{2})\.zim$"
                   % ("|".join(EDITIONS), "|".join(FLAVOURS)))


class EncyclopediaError(Exception):
    """The metalink can't be had. kind: "offline", "http", "meta" (it can't
    be read, or names another file)."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__("%s: %s" % (kind, detail) if detail else kind)
        self.kind, self.detail = kind, detail


# --- what is on the disk ------------------------------------------------------------

def parse_name(name: str) -> dict:
    """{"lang", "flavour", "date"} of a file name of ours, {} for anything else."""
    m = _FILE.match(name or "")
    return m.groupdict() if m else {}


def installed(state_dir: str = STATE_DIR) -> list[dict]:
    """The encyclopedias here, newest first: {"path", "name", "lang",
    "flavour", "date", "size"}."""
    out = []
    try:
        names = os.listdir(state_dir)
    except OSError:
        return out
    for name in names:
        info = parse_name(name)
        path = os.path.join(state_dir, name)
        if info and os.path.isfile(path):
            out.append(dict(info, path=path, name=name, size=os.path.getsize(path)))
    return sorted(out, key=lambda e: e["date"], reverse=True)


def for_language(lang: str, state_dir: str = STATE_DIR) -> list[dict]:
    """The encyclopedias to read for a question in `lang`, in order: that
    language's, then the others here (an Italian question about a subject
    the Italian edition lacks may find it in the English one)."""
    found = installed(state_dir)
    return [e for e in found if e["lang"] == lang] + [e for e in found if e["lang"] != lang]


# --- what Settings offers -------------------------------------------------------------

def languages(system_lang: str) -> list[str]:
    """The languages offered: the system language when Kiwix has it in
    EDITIONS, then English."""
    out = [system_lang] if system_lang in EDITIONS else []
    return out + ([] if "en" in out else ["en"])


def free_space(state_dir: str = STATE_DIR) -> int:
    folder = state_dir
    while not os.path.isdir(folder):
        folder = os.path.dirname(folder) or "/"
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return 0


def choices(system_lang: str, free: int) -> list[dict]:
    """Every edition offered, in the order shown: {"lang", "flavour", "size",
    "fits"}; fits: the disk keeps MARGIN free after it."""
    return [{"lang": lang, "flavour": flavour, "size": EDITIONS[lang][flavour],
             "fits": EDITIONS[lang][flavour] + MARGIN <= free}
            for lang in languages(system_lang) for flavour in FLAVOURS]


def default_choice(options: list[dict]) -> int:
    """The index offered first: the largest edition of the first language
    that fits, else its smallest one."""
    first = [i for i, o in enumerate(options) if o["lang"] == options[0]["lang"]]
    fitting = [i for i in first if options[i]["fits"]]
    return max(fitting, key=lambda i: options[i]["size"]) if fitting else first[0]


def gb(n: int) -> str:
    return fmt_number(n / 1e9, 1)


def language_name(lang: str) -> str:
    return {"it": tr("Italian"), "en": tr("English")}.get(lang, lang)


def choice_title(option: dict) -> str:
    """«Italian, full articles without pictures (10.7 GB)»."""
    if option["flavour"] == "mini":
        text = tr("{language}, introductions and key facts ({size} GB)")
    else:
        text = tr("{language}, full articles without pictures ({size} GB)")
    return text.format(language=language_name(option["lang"]), size=gb(option["size"]))


def installed_title(entry: dict) -> str:
    """«Wikipedia in Italian, 2026-11 edition (10.7 GB)»."""
    text = (tr("Wikipedia in Italian, {date} edition ({size} GB)") if entry["lang"] == "it"
            else tr("Wikipedia in English, {date} edition ({size} GB)"))
    return text.format(date=entry["date"], size=gb(entry["size"]))


def status_text(data: dict) -> str:
    """One sentence for the download state, for Settings."""
    state, done, total = data.get("state"), data.get("done", 0), data.get("total", 0)
    if state == "downloading":
        return tr("Downloading the encyclopedia: {done} of {total} GB.").format(
            done=gb(done), total=gb(total))
    if state == "paused":
        return tr("Paused at {done} of {total} GB. Click Resume to go on from there.").format(
            done=gb(done), total=gb(total))
    if state == "installing":
        return tr("Checking the downloaded file…")
    if state == "done":
        return tr("The offline encyclopedia is ready.")
    if state == "failed":
        return failure_text(data.get("reason", ""), data.get("need", 0))
    return ""


def failure_text(reason: str, need: int = 0) -> str:
    if reason == "offline":
        return tr("No internet connection. Connect and click Resume: the download goes on "
                  "from where it stopped.")
    if reason == "disk":
        return tr("Not enough free disk space: the encyclopedia needs {need} GB.").format(need=gb(need))
    if reason == "digest":
        return tr("The downloaded file was damaged and has been deleted. Click Resume to "
                  "download it again.")
    if reason == "live":
        return tr("In the live session the encyclopedia would fill the memory: install ZETA RAYS "
                  "first, then download it.")
    return tr("The download server didn't answer as expected. Try again later.")


# --- starting, pausing, removing (from Settings) ----------------------------------------

def start(lang: str, flavour: str, state_dir: str = STATE_DIR) -> bool:
    """Start (or resume) the download after the user's click; False when it
    can't start here (the reason is in the state)."""
    if lang not in EDITIONS or flavour not in FLAVOURS:
        return False
    return brain.start(state_dir, (WORKER, lang, flavour))


def remove(state_dir: str = STATE_DIR, wait: float = 5.0) -> None:
    """Stop a download and delete every file of the encyclopedia (call it in
    a thread: it waits up to `wait` seconds for the download to stop)."""
    if brain.worker_running(state_dir):
        brain.pause(state_dir)
        end = time.monotonic() + wait
        while brain.worker_running(state_dir) and time.monotonic() < end:
            time.sleep(0.1)
    try:
        entries = list(os.scandir(state_dir))
    except OSError:
        return
    for entry in entries:                  # the folder holds only the encyclopedia's files
        if entry.is_file(follow_symlinks=False):
            try:
                os.unlink(entry.path)
            except OSError:
                pass


# --- the download itself (zeta-encyclopedia) ----------------------------------------------

def metalink_url(lang: str, flavour: str, site: str = SITE) -> str:
    """The permanent address of the newest metalink of an edition."""
    return "%s/wikipedia_%s_all_%s.zim.meta4" % (site, lang, flavour)


def file_url(name: str, site: str = SITE) -> str:
    return "%s/wikipedia/%s" % (site, name)


_META_NAME = re.compile(r'<file\s+name="([^"]+)"')
_META_SIZE = re.compile(r"<size>(\d{1,15})</size>")
_META_SHA = re.compile(r'<hash\s+type="sha-256">([0-9a-fA-F]{64})</hash>')


def parse_metalink(text: str, lang: str, flavour: str) -> dict:
    """{"name", "size", "digest"} of the first file of a metalink (RFC 5854),
    checked: a file of this language and edition, a plausible size, a
    SHA-256. EncyclopediaError("meta") otherwise."""
    name, size, sha = (_META_NAME.search(text), _META_SIZE.search(text), _META_SHA.search(text))
    if not (name and size and sha):
        raise EncyclopediaError("meta", "incomplete metalink")
    info = parse_name(name.group(1))
    if info.get("lang") != lang or info.get("flavour") != flavour:
        raise EncyclopediaError("meta", "unexpected file %r" % name.group(1)[:80])
    size_n = int(size.group(1))
    if not 0 < size_n <= MAX_SIZE:
        raise EncyclopediaError("meta", "size %d" % size_n)
    return {"name": name.group(1), "size": size_n, "digest": "sha256:" + sha.group(1).lower()}


def fetch_metalink(lang: str, flavour: str, user_agent: str, site: str = SITE) -> dict:
    """The newest file of an edition, from download.kiwix.org."""
    req = urllib.request.Request(metalink_url(lang, flavour, site), headers={"User-Agent": user_agent})
    try:
        with open_url(req, META_TIMEOUT) as r:
            body = r.read(META_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise EncyclopediaError("http", str(e.code)) from None
    except OSError as e:
        raise EncyclopediaError("offline", str(e)) from None
    if len(body) > META_BYTES:
        raise EncyclopediaError("meta", "metalink too large")
    return parse_metalink(body.decode("utf-8", "replace"), lang, flavour)


class _Progress:
    """Writes the state while the file comes, at most once every
    brain.WRITE_EVERY; "installing" while the whole file is checked."""

    def __init__(self, state_dir, name, total):
        self.state_dir, self.name, self.total = state_dir, name, total
        self.last = 0.0

    def __call__(self, done):
        if done >= self.total:
            brain.write_state(self.state_dir, "installing", model=self.name, done=done, total=self.total)
            return
        now = time.monotonic()
        if now - self.last >= brain.WRITE_EVERY:
            self.last = now
            brain.write_state(self.state_dir, "downloading", model=self.name, done=done,
                              total=self.total)


def _drop_others(state_dir: str, keep: str, lang: str, partial_only: bool) -> None:
    """Delete the files of `lang` other than `keep`: the parts of another
    edition, and (partial_only False) the older complete editions."""
    for name in os.listdir(state_dir):
        partial = name.endswith(".partial")
        base = name[:-len(".partial")] if partial else name
        if base == keep or parse_name(base).get("lang") != lang or (partial_only and not partial):
            continue
        try:
            os.unlink(os.path.join(state_dir, name))
        except OSError:
            pass


def run(lang: str, flavour: str, state_dir: str = STATE_DIR, site: str = SITE,
        user_agent: str = "") -> int:
    """Download the newest file of an edition. One at a time per user (a
    second call returns at once). Exit code 0 also when paused."""
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    lock = brain.take_lock(state_dir)
    if lock is None:
        return 0
    try:
        return _run(lang, flavour, state_dir, site, user_agent)
    finally:
        os.close(lock)


def _run(lang, flavour, state_dir, site, user_agent) -> int:
    if not user_agent:
        from .websearch import _user_agent
        user_agent = _user_agent()
    try:
        plan = fetch_metalink(lang, flavour, user_agent, site)
    except EncyclopediaError as e:
        brain.write_state(state_dir, "failed", reason=e.kind, detail=e.detail)
        return 1
    name, size = plan["name"], plan["size"]
    final = os.path.join(state_dir, name)
    if brain.file_size(final) == size:
        brain.write_state(state_dir, "done", model=name, done=size, total=size)
        return 0
    _drop_others(state_dir, name, lang, partial_only=True)
    partial = final + ".partial"
    have = min(brain.file_size(partial), size)
    if free_space(state_dir) < size - have + MARGIN:
        brain.write_state(state_dir, "failed", reason="disk", need=size + MARGIN, done=have, total=size)
        return 1
    brain.write_state(state_dir, "installing" if have == size else "downloading", model=name,
                      done=have, total=size)
    try:
        complete = store.download_blob(file_url(name, site), partial, plan["digest"], size, user_agent,
                                       _Progress(state_dir, name, size),
                                       lambda: brain.pause_requested(state_dir))
    except store.StoreError as e:
        brain.write_state(state_dir, "failed", reason=e.kind, model=name, done=brain.file_size(partial),
                          total=size, need=size + MARGIN)
        return 1
    if not complete:
        brain.write_state(state_dir, "paused", model=name, done=brain.file_size(partial), total=size)
        return 0
    os.replace(partial, final)
    _drop_others(state_dir, name, lang, partial_only=False)
    brain.write_state(state_dir, "done", model=name, done=size, total=size)
    return 0
