# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: tidying a folder (5.0).

  tidy_folder(folder?, what?)  read: builds the PLAN and says it (nothing
                               moves): «tidy up my Downloads / the Desktop /
                               this folder» (what "all"),
                               «find the duplicates in Downloads» ("duplicates"),
                               «move the old photos to Pictures»
                               ("old_photos"; "photos" without «old»),
                               «organize my documents by topic» ("content":
                               documents by topic, photos by month and
                               place). The
                               folder: downloads by default, a well-known
                               place, a name or a path, or "this" (the folder
                               open in the file manager).
  tidy_run()                   normal: carries out the plan just shown; only
                               the local rule picks it, when the user answers
                               «yes» while the plan is fresh. ONE journal
                               entry with ONE Undo for the whole tidy.
  tidy_cancel()                read: «no» while the plan (or a suggested
                               name) is fresh: it is dropped, nothing is done.
  tidy_undo(record)            normal: the inverse, run by the journal's Undo
                               (agent/cap_undo.revert); never chosen otherwise.
  suggest_name(item?)          read: «suggest a name for this file»: a name
                               from the file's content (tidy.suggest_name);
                               renames nothing. For two minutes «rename it»
                               (or «yes») is rename_item with that name, with
                               its own Undo.

All five refuse in guest mode (they would move the owner's files, and the
journal that makes the Undo possible is closed then). The logic and the
safety rules are in intelligence/tidy.py; the words in i18n-data/tidy.json.
Only tidy_folder has model words (agent.json): the model may prepare a plan,
never carry one out.
"""
from __future__ import annotations

import os
import re
import time

from i18n import language, tr
from i18n_data import load

from . import state as S
from .capabilities import Outcome, capabilities

_W = load("tidy")
_TIDY = re.compile(_W["tidy"])
_DUPS = re.compile(_W["duplicates"])
_PHOTOS = re.compile(_W["photos"])
_OLD = re.compile(_W["old_words"])
_ARTICLES = re.compile(_W["articles"])
_FOLDER = re.compile(_W["folder_words"])
_THIS = re.compile(_W["this"])
_YES = re.compile(_W["yes"])
_NO = re.compile(_W["no"])
_BY_CONTENT = re.compile(_W["by_content"])
_SUGGEST = re.compile(_W["suggest_name"])
_THIS_FILE = re.compile(_W["this_file"])
_RENAME_YES = re.compile(_W["rename_yes"])
RUN = S.run                      # the commands run here (tests replace it)
MODES = ("all", "duplicates", "photos", "old_photos", "content")
SUGGESTION_SECONDS = 120         # how long «rename it» takes the name just suggested
RECENT_DAYS = 7                  # the file in front: one used in the last week
# the name suggested last: {"at", "path", "name"} (in memory only)
_suggested = {"at": 0.0, "path": "", "name": "", "said": ""}


def _T():
    from .. import tidy
    return tidy


def _not_for_guests(args):
    from .. import guest
    if guest.active():
        return Outcome(False, tr("I'm in guest mode: I don't move the owner's files. To end guest mode, use "
                                 "the switch in the Control Center or in Settings › Privacy."),
                       {"log": "guest mode"})
    return None


_not_for_guests.guest_guard = True       # listed by cap_privacy.guarded()


# ================================================================ the local rule
def _place_arg(text: str) -> str | None:
    """The folder said, as an argument: a well-known place («my downloads» ->
    "downloads"), "this", a path, or the name after «the folder»; None when
    it is none of these (then the sentence is not about tidying)."""
    from . import capabilities as C
    p = (text or "").strip(" .,:;!?")
    if _THIS.fullmatch(p):
        return "this"
    prev = None
    while prev != p:
        prev, p = p, _ARTICLES.sub("", p, count=1).strip()
    if _THIS.fullmatch(p):
        return "this"
    if p.startswith(("/", "~")):
        return p
    if p in C.PLACES:
        return p
    m = _FOLDER.fullmatch(p)
    if m:
        name = (m.group("name") or m.group("name2") or "").strip()
        while True:
            stripped = _ARTICLES.sub("", name, count=1).strip()
            if stripped == name:
                break
            name = stripped
        return name or None
    return None


def _waiting_plan(now=None):
    """The plan waiting for an answer: fresh, and nothing else done since
    (an action in the journal, or a newer list of fixes from «explain and
    repair», which has its own «do it»)."""
    T = _T()
    plan = T.pending_plan(now)
    if plan is None:
        return None
    try:
        from . import journal
        newest = journal.recent(1)
        # (the journal keeps times to the millisecond, rounded)
        if newest and newest[0].time > plan["made"] + 0.001:
            return None
    except Exception:  # noqa: BLE001 - no journal: the plan's own time is enough
        pass
    try:
        from .. import repair
        if os.path.getmtime(repair.FIXES_FILE) > plan["made"]:
            return None
    except (OSError, ImportError, AttributeError):
        pass
    return plan


def _fresh_suggestion(now=None):
    """The name suggested in the last SUGGESTION_SECONDS when nothing was
    done since (the rename itself, or any other action in the journal), or
    None."""
    s = _suggested
    now = time.time() if now is None else now
    if not s["path"] or not 0 <= now - s["at"] <= SUGGESTION_SECONDS:
        return None
    try:
        from . import journal
        newest = journal.recent(1)
        if newest and newest[0].time > s["at"] + 0.001:
            return None
    except Exception:  # noqa: BLE001 - no journal: the suggestion's own time is enough
        pass
    return s


def _last_said(text: str) -> bool:
    """ZETA's last saved answer is `text`: a plain «yes» answers the name
    suggested only right after it, not a question asked in between."""
    try:
        from .. import store
        turns = store.recent_turns(1)
    except Exception:  # noqa: BLE001 - no conversation store: only «rename it» renames
        return False
    return bool(text) and any(role == "assistant" and text in content for role, content, _a in turns)


def understand(t):
    """(capability, arguments) or None. `t` as understanding.py gives it:
    lowercase, no accents, polite words removed."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    yes, no = _YES.fullmatch(t), _NO.fullmatch(t)
    named = _fresh_suggestion()
    if named and (_RENAME_YES.fullmatch(t) or (yes and _last_said(named["said"]))):
        return "rename_item", {"item": named["path"], "new_name": named["name"]}
    if named and no:
        return "tidy_cancel", {}
    if yes or no:
        if _waiting_plan() is None:
            return None
        return ("tidy_run", {}) if yes else ("tidy_cancel", {})
    m = _SUGGEST.fullmatch(t)
    if m:
        item = next((g for g in m.groups() if g), "").strip()
        return "suggest_name", {"item": "this" if _THIS_FILE.fullmatch(item) else item}
    m = _PHOTOS.fullmatch(t)
    if m:
        what = "old_photos" if _OLD.search(t) else "photos"
        if m.group("place"):
            place = _place_arg(m.group("place"))
            return ("tidy_folder", {"folder": place, "what": what}) if place else None
        return "tidy_folder", {"folder": "downloads", "what": what}
    m = _DUPS.fullmatch(t)
    if m:
        said = m.group("place") or m.group("place2")
        place = _place_arg(said) if said else "downloads"
        return ("tidy_folder", {"folder": place, "what": "duplicates"}) if place else None
    m = _TIDY.fullmatch(t)
    if m:
        said = m.group("place")
        by_content = _BY_CONTENT.search(said)
        place = _place_arg(said[:by_content.start()] if by_content else said)
        return ("tidy_folder", {"folder": place, "what": "content" if by_content else "all"}) if place else None
    return None


# ================================================================ helpers
def shown_folder() -> str | None:
    """The folder open in the file manager most recently used (its window
    title, as intelligence/resume.py reads it)."""
    from .. import resume
    wins = sorted(S.windows() or [], key=lambda w: w.get("focusHistoryID", 1 << 30))
    for w in wins:
        cls = S.norm(str(w.get("class") or w.get("initialClass") or "")).replace(" ", "")
        if cls in resume.FILE_MANAGERS or cls.split(".")[-1] in resume.FILE_MANAGERS:
            folder = resume.folder_from_title(w.get("title") or "")
            if folder:
                return folder
    return None


def _folder(said: str):
    """(folder, None) or (None, Outcome)."""
    from . import capabilities as C
    said = (said or "downloads").strip()
    if S.norm(said) == "this" or _THIS.fullmatch(S.norm(said)):
        folder = shown_folder()
        if not folder:
            return None, Outcome(False, tr("Which folder? Open it in Files, or tell me its name."))
        return folder, None
    folder = C.folder_of(said)
    if not folder:
        return None, Outcome(False, tr("I can't find the folder “{folder}”.").format(folder=said))
    return folder, None


def _xdg() -> dict:
    from . import capabilities as C
    return {"documents": C.folder_of("documents"), "images": C.folder_of("pictures"),
            "videos": C.folder_of("videos"), "music": C.folder_of("music")}


def _trash(path: str) -> bool:
    """The Trash, never a permanent delete: if gio refuses, the file stays."""
    rc, _o, _e = RUN(["gio", "trash", "--", path], timeout=30)
    return rc == 0 and not os.path.lexists(path)


# ================================================================ the capabilities
@capabilities("tidy_folder",
              "Prepares a plan to tidy a folder (files into subfolders by kind, photos by month, duplicates "
              "to the Trash), or to find its duplicates, or to move the old photos into Pictures. It only "
              "shows the plan: nothing moves until the user says yes.",
              {"folder": "downloads, desktop, a folder name or path, or this (the folder open in Files); "
                         "default downloads",
               "what": "all, duplicates, photos, old_photos or content (documents by topic, photos by "
                       "month and place; default all)"},
              risk="read", check=_not_for_guests)
def tidy_folder(args):
    T = _T()
    what = (args.get("what") or "all").strip().lower()
    if what not in MODES:
        what = "all"
    folder, err = _folder(args.get("folder") or "downloads")
    if err:
        return err
    roots = T.protected_roots()
    problem = T.folder_problem(folder, roots=roots)
    if problem:
        return Outcome(False, T.folder_problem_text(problem, args.get("folder") or folder))
    xdg = _xdg()
    mode = "photos" if what in ("photos", "old_photos") else what
    if mode == "photos" and not xdg.get("images"):
        return Outcome(False, tr("I can't find your Pictures folder."))
    if mode == "photos" and T.folder_problem(xdg["images"], roots=roots) == "network":
        return Outcome(False, T.folder_problem_text("network"))
    read_text = place = None
    if mode == "content":
        read_text, place = T.DocumentText(), T.PhotoPlace(T.zone_cities(), _home_position())
    try:
        plan = T.build_plan(folder, mode, lang=language(), xdg=xdg, opened=T.open_paths(),
                            refs=T.reference_text(), roots=roots,
                            old_days=T.OLD_DAYS if what == "old_photos" else 0,
                            read_text=read_text, place=place)
    finally:
        if read_text is not None:
            read_text.close()
    _suggested["path"] = ""                      # a newer request: «yes» is about this plan
    if T.has_work(plan):
        T.save_plan(plan)
    else:
        T.drop_plan()
    return Outcome(True, T.describe(plan), {"log": T.summary(plan), "plan": plan["id"]})


@capabilities("tidy_run", "Carries out the tidy plan just shown, after the user said yes.", {},
              check=_not_for_guests)
def tidy_run(args):
    T = _T()
    plan = _waiting_plan()
    if plan is None:
        return Outcome(False, tr("There's no plan waiting: ask me again to tidy a folder."))
    T.drop_plan()                                # one «yes», one run
    roots = T.protected_roots()
    problem = T.folder_problem(plan["folder"], roots=roots)
    if problem:
        return Outcome(False, T.folder_problem_text(problem, plan["folder"]))
    from .cap_undo import find_trashed
    record = T.run(plan, trash=_trash, find_trashed=find_trashed, opened=T.open_paths(), roots=roots,
                   now=time.time())
    ok, text = T.describe_run(record)
    data = {"log": "tidy: %d moved, %d to the Trash, %d changed, %d failed" % (
        len(record["moved"]), len(record["trashed"]), record["changed"],
        record["move_failed"] + record["trash_failed"])}
    if ok:
        try:
            T.save_record(record)
            data["undo"] = {"capability": "tidy_undo", "arguments": {"record": record["id"]},
                            "label": tr("Put {folder} back as it was").format(folder=T.short(record["folder"]))}
        except OSError:
            text += "\n" + tr("I couldn't save the list of what I moved: this tidy can't be undone.")
    return Outcome(ok, text, data)


@capabilities("tidy_cancel", "Drops the tidy plan or the file name just shown (the user said no).", {},
              risk="read", check=_not_for_guests)
def tidy_cancel(args):
    _T().drop_plan()
    _suggested["path"] = ""
    return Outcome(True, tr("OK, I left everything as it was."))


@capabilities("tidy_undo", "Puts back what a tidy moved (used by Undo).", {"record": "the tidy's record"},
              ["record"], check=_not_for_guests)
def tidy_undo(args):
    T = _T()
    record = T.load_record(str(args.get("record") or ""))
    if record is None:
        return Outcome(False, tr("I can't undo it: {reason}.").format(
            reason=tr("the list of what I moved is gone")))
    from . import cap_undo
    ok, text = T.undo(record, move_back=cap_undo._op_move_back, restore=cap_undo._op_restore)
    if ok:
        try:
            os.remove(T._record_path(record["id"]))
        except (OSError, TypeError):
            pass
    return Outcome(ok, text, {"log": "tidy undo: " + ("done" if ok else "refused")})


# ================================================================ a name from the content
def _home_position():
    """(latitude, longitude) of the town saved for the weather, or None."""
    try:
        from ..sources import places
        p = places.load()
    except Exception:  # noqa: BLE001 - no saved town: no place is skipped as "home"
        return None
    return (p.latitude, p.longitude) if p else None


def file_in_front(now=None):
    """The file open in the window in front: a file used in the last
    RECENT_DAYS (recently-used.xbel) whose name is in that window's title."""
    from .. import reading, resume
    w = reading.target_window()
    title = (w or {}).get("title") or ""
    if not title:
        return None
    since = (time.time() if now is None else now) - RECENT_DAYS * 86400
    for f in resume.recent_files(since):
        if resume._in_title(f["path"], [title]):
            return f["path"]
    return None


def _photo_facts(path: str, mtime: float):
    """(caption written by the vision model, day taken «YYYY-MM-DD»): from
    the Photos index when the photo is in it, else from its EXIF and date."""
    import sqlite3
    from system import photos
    caption, taken = "", None
    try:
        db = sqlite3.connect("file:%s?mode=ro" % photos.DB, uri=True, timeout=5)
        try:
            row = db.execute("SELECT caption, taken FROM photos WHERE path = ?", (path,)).fetchone()
        finally:
            db.close()
        if row:
            caption, taken = row[0] or "", row[1]
    except sqlite3.Error:
        pass
    if not taken:
        taken = photos.parse_exif_date(photos.read_exif(path).get("taken", "")) or mtime
    return caption, time.strftime("%Y-%m-%d", time.localtime(taken))


def _suggestion(path: str) -> str | None:
    T = _T()
    name = os.path.basename(path)
    ext = T.split_name(name)[1]
    st = os.stat(path)
    if T.kind_of(name) == "images":
        caption, taken = _photo_facts(path, st.st_mtime)
        city = T.PhotoPlace(T.zone_cities(), _home_position())(path)
        return T.photo_name(caption, taken, city or "", ext)
    reader = T.DocumentText()
    try:
        text = reader(path, st.st_mtime, st.st_size)
    finally:
        reader.close()
    return T.document_name(text, ext, language())


@capabilities("suggest_name",
              "Suggests a name for one file from its content (a document's topic, title and date; a photo's "
              "day, place and description). It renames nothing: the user then says «rename it».",
              {"item": "the file: a name, a path, or this (the file open in the window in front)"},
              risk="read", check=_not_for_guests)
def suggest_name(args):
    from . import capabilities as C
    item = (args.get("item") or "this").strip()
    if item == "this" or _THIS_FILE.fullmatch(S.norm(item)):
        path = file_in_front()
        if not path:
            return Outcome(False, tr("Which file? Tell me its name, or open it and ask me again."))
    else:
        path, err = C._single_item(item)
        if err:
            return err
    if not os.path.isfile(path) or not C._inside_home(path):
        return Outcome(False, tr("I only suggest names for files in your home folder or on external drives."))
    if _T().is_protected(path, _T().protected_roots()):
        return Outcome(False, tr("That file is protected: I don't read it."))
    old = os.path.basename(path)
    new = _suggestion(path)
    if not new:
        return Outcome(False, tr("I couldn't tell a name from the content of “{name}”.").format(name=old),
                       {"log": "suggest name: nothing found"})
    if new == old:
        return Outcome(True, tr("“{name}” already says what it is: I'd keep it.").format(name=old),
                       {"log": "suggest name: same"})
    _T().drop_plan()                             # a newer request: «yes» is about this name
    said = tr("I'd call “{old}” “{new}”. Say “rename it” to use this name.").format(old=old, new=new)
    _suggested.update(at=time.time(), path=path, name=new, said=said)
    return Outcome(True, said, {"log": "suggest name", "form": "folder"})
