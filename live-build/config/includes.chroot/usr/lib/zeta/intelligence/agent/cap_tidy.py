# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: tidying a folder (5.0).

  tidy_folder(folder?, what?)  read: builds the PLAN and says it (nothing
                               moves): «tidy up my Downloads / the Desktop /
                               this folder» (what "all"),
                               «find the duplicates in Downloads» ("duplicates"),
                               «move the old photos to Pictures»
                               ("old_photos"; "photos" without «old»). The
                               folder: downloads by default, a well-known
                               place, a name or a path, or "this" (the folder
                               open in the file manager).
  tidy_run()                   normal: carries out the plan just shown; only
                               the local rule picks it, when the user answers
                               «yes» while the plan is fresh. ONE journal
                               entry with ONE Undo for the whole tidy.
  tidy_cancel()                read: «no» while the plan is fresh: it is
                               dropped, nothing is done.
  tidy_undo(record)            normal: the inverse, run by the journal's Undo
                               (agent/cap_undo.revert); never chosen otherwise.

All four refuse in guest mode (they would move the owner's files, and the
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
RUN = S.run                      # the commands run here (tests replace it)
MODES = ("all", "duplicates", "photos", "old_photos")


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


def understand(t):
    """(capability, arguments) or None. `t` as understanding.py gives it:
    lowercase, no accents, polite words removed."""
    t = " ".join((t or "").replace("’", "'").split()).strip(" .,:;!?")
    if not t:
        return None
    yes, no = _YES.fullmatch(t), _NO.fullmatch(t)
    if yes or no:
        if _waiting_plan() is None:
            return None
        return ("tidy_run", {}) if yes else ("tidy_cancel", {})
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
        place = _place_arg(m.group("place"))
        return ("tidy_folder", {"folder": place, "what": "all"}) if place else None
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
               "what": "all, duplicates, photos or old_photos (default all)"},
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
    plan = T.build_plan(folder, mode, lang=language(), xdg=xdg, opened=T.open_paths(),
                        refs=T.reference_text(), roots=roots,
                        old_days=T.OLD_DAYS if what == "old_photos" else 0)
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


@capabilities("tidy_cancel", "Drops the tidy plan just shown (the user said no).", {}, risk="read",
              check=_not_for_guests)
def tidy_cancel(args):
    _T().drop_plan()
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
