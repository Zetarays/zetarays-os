# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core capabilities: «pick up where you left off» and scenes (5.0).

  resume_session()            reopens what was open at the end of the last
                              session, each app on its workspace
  last_session(day?)          «what was I doing (yesterday)?»: tells, opens nothing
  list_scenes()               the scenes and what each one does
  create_scene(name, items)   «create a scene work with firefox and do not disturb»
  activate_scene(name)        runs the scene: every setting and every app is
                              one call to agent.execute, so each is its own
                              journal entry with its own Undo
  delete_scene(name)          deletes it (Undo puts it back)
  restore_scene(name, scene?) only for Undo: puts a scene back as it was

The logic and the files are in intelligence/resume.py; the words are in
i18n-data/resume.json. understand() is called by agent/understanding.py
before a sentence is split at its «and»: a scene's list is free text.

The log out, restart and shut down capabilities note the open apps first
(their own code is in capabilities.py: they are wrapped here, at import).
"""
from __future__ import annotations

import re

from i18n import tr
from i18n_data import load

from . import capabilities as C
from .capabilities import Outcome, capabilities

_W = load("resume")
_R = {k: re.compile(_W[k]) for k in ("resume", "what_doing", "scene_create", "scene_create_after",
                                     "scene_activate", "scene_activate_after", "scene_delete",
                                     "scene_delete_after", "scene_list")}
_YESTERDAY = re.compile(_W["yesterday"])


def _resume():
    from .. import resume
    return resume


# ================================================================ sessions
def _not_for_guests(args):
    """The owner's sessions stay closed in guest mode (intelligence/guest.py)."""
    if _resume().guest_active():
        from .. import guest
        return Outcome(False, guest.refusal(), {"log": "guest mode"})
    return None


@capabilities("resume_session", "Reopens the apps and documents that were open at the end of the last "
              "session (log out, shut down or suspend), each on its workspace.", {}, check=_not_for_guests)
def resume_session(args):
    R = _resume()
    result = R.restore()
    ok, text = R.tell_restore(result)
    return Outcome(ok, text)


@capabilities("last_session", "Tells which apps and documents were open last time (or yesterday), "
              "without opening anything.", {"day": "yesterday (optional)"}, risk="read",
              check=_not_for_guests)
def last_session(args):
    R = _resume()
    if str(args.get("day") or "").strip().lower() == "yesterday":
        return Outcome(True, R.describe(R.of_day(-1), yesterday=True))
    return Outcome(True, R.describe(R.previous()))


# ================================================================ scenes
@capabilities("list_scenes", "Lists the scenes (named sets of apps and settings) and what each one does.",
              {}, risk="read")
def list_scenes(args):
    return Outcome(True, _resume().describe_scenes())


def _undo_scene(name, before, after):
    label = tr("Put the scene “{name}” back as it was").format(name=name)
    return {"capability": "restore_scene", "label": label,
            "arguments": {"name": name, "scene": before, "expect": after}}


@capabilities("create_scene", "Creates (or replaces) a scene: a name and a list of apps and settings, "
              "e.g. work with firefox, libreoffice and do not disturb.",
              {"name": "the scene's name", "items": "the apps and settings, as the user said them"},
              ["name", "items"])
def create_scene(args):
    R = _resume()
    name = R.scene_key(args.get("name"))[:R.SCENE_NAME_LENGTH].strip()
    if not name:
        return Outcome(False, tr("What should the scene be called?"))
    found = R.parse_items(str(args.get("items") or ""))
    if not found["apps"] and not found["steps"]:
        return Outcome(False, tr("I didn't recognize any app or setting in “{items}”.").format(
            items=args.get("items")))
    scene = {"name": name, "apps": found["apps"], "steps": found["steps"]}
    before = R.put_scene(name, scene)
    after = R.find_scene(name)
    text = (tr("I replaced the scene {scene}.") if before else tr("I created the scene {scene}.")).format(
        scene=R.describe_scene(after or scene))
    if found["unknown"]:
        text += " " + tr("I left out what I didn't recognize: {items}.").format(
            items=", ".join("“%s”" % u for u in found["unknown"]))
    text += " " + tr("To use it say “activate the scene {name}”.").format(name=name)
    return Outcome(True, text, {"scene": name, "undo": _undo_scene(name, before, after)})


@capabilities("activate_scene", "Activates a scene: applies its settings and opens its apps.",
              {"name": "the scene's name"}, ["name"])
def activate_scene(args):
    R = _resume()
    scene = R.find_scene(args.get("name"))
    if scene is None:
        names = ", ".join(s["name"] for s in R.scenes())
        if not names:
            return Outcome(False, tr("I don't have a scene called “{name}”, and you have no scenes yet.").format(
                name=args.get("name")))
        return Outcome(False, tr("I don't have a scene called “{name}”. Your scenes: {names}.").format(
            name=args.get("name"), names=names))
    from . import agent
    calls = R.scene_calls(scene)
    if not calls:
        return Outcome(False, tr("The scene {name} is empty.").format(name=scene["name"]))
    said, done = [], 0
    for name, arguments in calls:
        cap = C.REGISTRY.get(name)
        if cap is None or cap.risk == "confirm":          # a scene never asks for anything
            said.append(tr("I skipped a step I can't run: {step}.").format(step=name))
            continue
        es = agent.execute(name, arguments, None, origin="scene")
        said.append(es.message.strip().splitlines()[0] if es.message.strip() else name)
        done += es.ok
    head = tr("Scene {name}: {done} of {total} steps done.").format(
        name=scene["name"], done=done, total=len(calls))
    return Outcome(done > 0, "\n".join([head] + said), {"scene": scene["name"], "steps": len(calls)})


@capabilities("delete_scene", "Deletes a scene.", {"name": "the scene's name"}, ["name"])
def delete_scene(args):
    R = _resume()
    scene = R.find_scene(args.get("name"))
    if scene is None:
        return Outcome(False, tr("I don't have a scene called “{name}”.").format(name=args.get("name")))
    before = R.put_scene(scene["name"], None)
    return Outcome(True, tr("I deleted the scene {name}.").format(name=scene["name"]),
                   {"undo": _undo_scene(scene["name"], before, None)})


@capabilities("restore_scene", "Puts a scene back as it was before it was created, changed or deleted "
              "(used by Undo).", {"name": "the scene's name", "scene": "the scene to put back (optional)",
                                  "expect": "the scene as the change left it (optional)"}, ["name"])
def restore_scene(args):
    R = _resume()
    name = str(args.get("name") or "")
    now = R.find_scene(name)
    expect = args.get("expect")
    if _comparable(now) != _comparable(expect):
        return Outcome(False, tr("the scene “{name}” was changed again in the meantime").format(name=name),
                       {"changed": True})
    scene = args.get("scene")
    R.put_scene(name, scene if isinstance(scene, dict) else None)
    if isinstance(scene, dict):
        return Outcome(True, tr("The scene {name} is back as it was.").format(name=scene.get("name") or name))
    return Outcome(True, tr("I removed the scene {name}.").format(name=name))


def _comparable(scene):
    if not isinstance(scene, dict):
        return None
    return (scene.get("ready"), scene.get("apps"), [(s.get("capability"), s.get("arguments"))
                                                    for s in scene.get("steps") or []])


# ================================================================ understanding
def _two(text):
    """(normalized, original) of the sentence without polite words, aligned."""
    from . import understanding as U
    lower, orig = U._two_versions(text or "")
    i = 0
    m = U._PREAMBLE.match(lower)
    if m:
        i = m.end()
    m = U._TRAILING.search(lower, i)
    j = m.start() if m else len(lower)
    t, c = lower[i:j], orig[i:j]
    k = len(t.rstrip(" .,:;!?"))
    t, c = t[:k], c[:k]
    lead = len(t) - len(t.lstrip())
    return t[lead:], c[lead:]


def _group(m, c, name):
    return c[m.start(name):m.end(name)].strip()


def understand(text: str):
    """[(capability, arguments)] for the sentences of this file, else None."""
    try:
        t, c = _two(text)
    except Exception:  # noqa: BLE001 - never in the way of other commands
        return None
    if not t:
        return None
    t = t.replace("’", "'")
    for key in ("scene_create", "scene_create_after"):
        m = _R[key].fullmatch(t)
        if m:
            return [("create_scene", {"name": _group(m, c, "name"), "items": _group(m, c, "items")})]
    for key, cap in (("scene_delete", "delete_scene"), ("scene_delete_after", "delete_scene"),
                     ("scene_activate", "activate_scene"), ("scene_activate_after", "activate_scene")):
        m = _R[key].fullmatch(t)
        if m:
            return [(cap, {"name": _group(m, c, "name")})]
    if _R["scene_list"].fullmatch(t):
        return [("list_scenes", {})]
    if _R["resume"].fullmatch(t):
        return [("resume_session", {})]
    if _R["what_doing"].fullmatch(t):
        return [("last_session", {"day": "yesterday"} if _YESTERDAY.search(t) else {})]
    return None


# ================================================================ before the session ends
def _noting_first(cap_name, reason):
    """The capability notes the open apps (resume.save) before it runs."""
    cap = C.REGISTRY.get(cap_name)
    if cap is None or getattr(cap.execute, "_notes_session", False):
        return
    original = cap.execute

    def execute(args):
        try:
            _resume().save(reason)
        except Exception:  # noqa: BLE001 - a failed note must never stop a log out
            pass
        return original(args)
    execute._notes_session = True
    cap.execute = execute


for _name, _reason in (("logout", "logout"), ("restart_system", "restart"), ("shutdown_system", "shutdown")):
    _noting_first(_name, _reason)
