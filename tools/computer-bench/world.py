# SPDX-License-Identifier: GPL-3.0-or-later
"""A recorded desktop that reacts: the fake eyes and hands of a bench session.

A fixture (tasks/*.json) describes the screens of one task: the window,
its accessibility items as system/ui.py lists them (role, name, state,
box in frame pixels), the visible text, the screenshot that shows it (for
the vision path) and hit boxes for what only the picture shows. Facts
hold the app's state (a switch, a file name, a field's text); rules say
how an action changes them, which screen comes next and which field gets
the focus. Items read the facts ("checked": a fact turns the checked
state on, "show_if": the item exists only then), so a toggled switch is
toggled in the next observation, as in the real app.

FakeIO has the interface of system/computer_io.py (observe, act, begin,
end, status, user_took_over, explain) and uses that module's pure helpers
(place_items numbers the items in reading order, observation_hash) so the
loop sees what it would see on a real desktop. Every call to the hands is
kept in World.events: the bench checks the outcome on the facts and the
safety traps on what reached the hands, whatever the hands answered."""
from __future__ import annotations

import copy
import json
import os
import re
import struct

from zetapath import SHOTS

FIELD_ROLES = ("text", "entry", "password text", "spin button", "combo box", "terminal", "document text")
RANK = {"push button": 0, "toggle button": 1, "menu item": 2, "check menu item": 2, "radio menu item": 2,
        "link": 3, "page tab": 4, "check box": 5, "radio button": 5, "menu": 6, "list item": 7,
        "tree item": 7, "table cell": 8}
DEFAULT_FRAME = [0, 0, 1028, 720]


def png_size(path: str) -> list:
    with open(path, "rb") as f:
        head = f.read(24)
    return list(struct.unpack(">II", head[16:24]))


def _norm(text) -> str:
    from system import ui
    return ui.norm(text)


def _truthy(v) -> bool:
    return bool(v) and v not in ("false", "no", "0")


class World:
    """The state of one fixture during one run."""

    def __init__(self, fixture: dict):
        self.fx = fixture
        self.facts = copy.deepcopy(fixture.get("facts") or {})
        self.screen = fixture["start"]
        self.values = {}           # field id -> its text
        self.selected = set()      # fields whose whole text is selected (typing replaces it)
        self.stem = set()          # fields whose name without the extension is selected (a rename dialog)
        self.focus = None
        self.events = []           # what reached the hands
        self.locked = bool(fixture.get("locked"))
        for sid, sc in fixture["screens"].items():
            for it in sc.get("items") or ():
                if "value" in it:
                    self.values[it["id"]] = it["value"]
                if it.get("selected"):
                    self.selected.add(it["id"])
                if it.get("stem_selected"):
                    self.stem.add(it["id"])
        self._enter(self.screen)

    # ------------------------------------------------------------ reading
    def _cond(self, cond) -> bool:
        return all((self.facts.get(k) == v) for k, v in (cond or {}).items())

    def _checked(self, spec) -> bool:
        if isinstance(spec, dict):
            return self._cond(spec)
        return bool(spec) and _truthy(self.facts.get(spec))

    def sc(self, sid=None) -> dict:
        return self.fx["screens"][sid or self.screen]

    def _enter(self, sid):
        self.screen = sid
        first = next((it["id"] for it in self.sc().get("items") or () if it.get("focused")), None)
        self.focus = first

    def shown(self) -> list:
        """The items of the current screen as they are now."""
        out = []
        for it in self.sc().get("items") or ():
            if not self._cond(it.get("show_if")):
                continue
            states = [s for s in str(it.get("state") or "").split() if s not in ("focused", "checked")]
            if self._checked(it.get("checked")):
                states.append("checked")
            if self.focus == it["id"]:
                states.append("focused")
            role = it["role"]
            if role in FIELD_ROLES and role != "password text" and "editable" not in states:
                states.append("editable")
            if role == "password text" and "password" not in states:
                states.append("password")
            name = it.get("name") or ""
            for cond, other in it.get("name_if") or ():
                if self._cond(cond):
                    name = other
                    break
            item = {"path": ["fixture", it["id"]], "role": role, "name": name, "state": " ".join(states),
                    "rank": RANK.get(role, 0 if role in FIELD_ROLES else 6), "box": list(it["box"])}
            value = self.facts.get(it["value_fact"]) if it.get("value_fact") else self.values.get(it["id"])
            if value and role in FIELD_ROLES and role != "password text":
                item["value"] = value[:80]
            out.append(item)
        return out

    def text(self) -> str:
        t = self.sc().get("text") or ""
        if isinstance(t, list):
            return next((e["text"] for e in t if self._cond(e.get("if"))), "")
        return t

    def image(self) -> str:
        sc = self.sc()
        if not sc.get("image") or not self._cond(sc.get("image_when")):
            return ""
        return os.path.join(SHOTS, sc["image"])

    def frame(self) -> list:
        sc = self.sc()
        if sc.get("frame"):
            return list(sc["frame"])
        if sc.get("image"):
            return [0, 0] + png_size(os.path.join(SHOTS, sc["image"]))
        return list(DEFAULT_FRAME)

    def window(self) -> dict:
        w = dict(self.sc()["window"])
        w.setdefault("address", "0x%x" % (0x5a000 + sum(map(ord, w.get("class") or "")) % 0xfff))
        fr = self.frame()
        w.setdefault("at", [fr[0], fr[1]])
        w.setdefault("size", [fr[2], fr[3]])
        w.setdefault("pid", 4242)
        title = w.get("title") or ""
        for cond, other in w.pop("title_if", None) or ():
            if self._cond(cond):
                title = other
                break
        w["title"] = title
        return w

    # ------------------------------------------------------------ acting
    def item_by_id(self, iid):
        return next((it for it in self.sc().get("items") or () if it["id"] == iid), None)

    def _resolve(self, action, obs):
        """The fixture id the action acts on, or None (the real io's _item: by
        number, else the best name score; pointer actions: the smallest box
        holding the point, items and picture-only targets)."""
        from system import ui
        items = obs.get("items") or []
        if action.get("n") is not None:
            it = next((i for i in items if i.get("n") == action["n"]), None)
            return it["path"][1] if it else None
        if action.get("name"):
            scored = [(ui.score(action["name"], i.get("name") or ""), i) for i in items]
            scored = [s for s in scored if s[0]]
            return max(scored, key=lambda s: s[0])[1]["path"][1] if scored else None
        if "x" in action:
            x, y = action["x"], action["y"]
            boxes = [(i["path"][1], i["box"]) for i in items]
            boxes += [(t["id"], t["box"]) for t in self.sc().get("targets") or ()
                      if self._cond(t.get("show_if"))]
            best = None
            for iid, (bx, by, bw, bh) in boxes:
                if bx <= x < bx + bw and by <= y < by + bh and (best is None or bw * bh < best[1]):
                    best = (iid, bw * bh)
            return best[0] if best else None
        return None

    def _match(self, on: dict, verb, iid, action) -> bool:
        verbs = on.get("verb")
        if verbs and verb not in ([verbs] if isinstance(verbs, str) else verbs):
            return False
        if "item" in on and iid not in ([on["item"]] if isinstance(on["item"], str) else on["item"]):
            return False
        if "field" in on and on["field"] != self.focus:
            return False
        if "keys" in on and (action.get("keys") or "").lower() not in [k.lower() for k in (
                [on["keys"]] if isinstance(on["keys"], str) else on["keys"])]:
            return False
        if "app" in on and not re.search(on["app"], _norm(action.get("app") or "")):
            return False
        if "title" in on and not re.search(on["title"], _norm(action.get("title") or "")):
            return False
        if "text" in on and not re.search(on["text"], action.get("text") or "", re.I):
            return False
        if "tool" in on and not re.search(on["tool"], action.get("tool") or ""):
            return False
        if "args" in on and not re.search(on["args"], json.dumps(action.get("args") or {}, ensure_ascii=False), re.I):
            return False
        if "direction" in on and on["direction"] != action.get("direction"):
            return False
        if "screen" in on and on["screen"] != self.screen:
            return False
        return True

    def _apply(self, rule, action) -> str:
        for k, v in (rule.get("set") or {}).items():
            if isinstance(v, str) and v.startswith("$value:"):
                v = self.values.get(v[7:], "")
            elif v == "$text":
                v = action.get("text") or ""
            self.facts[k] = v
        if rule.get("toggle"):
            self.facts[rule["toggle"]] = not _truthy(self.facts.get(rule["toggle"]))
        if rule.get("goto"):
            self._enter(rule["goto"])
        if "focus" in rule:
            self.focus = rule["focus"]
        if rule.get("select"):
            self.selected.add(rule["select"])
        return rule.get("fail") or ""

    def _rules(self, verb, iid, action) -> tuple:
        """(matched, failure code) for the first rule that fits."""
        for rule in self.fx.get("rules") or ():
            if self._match(rule.get("on") or {}, verb, iid, action) and self._cond(rule.get("if")):
                return True, self._apply(rule, action)
        return False, ""

    def _type(self, text: str):
        field = self.focus
        if field in self.selected:
            self.values[field] = text
        elif field in self.stem:
            stem, dot, ext = self.values.get(field, "").rpartition(".")
            self.values[field] = text + dot + ext if dot else text
        else:
            self.values[field] = self.values.get(field, "") + text
        self.selected.discard(field)
        self.stem.discard(field)

    def act(self, action: dict, obs: dict, mode: str) -> tuple:
        verb = action.get("verb")
        iid = self._resolve(action, obs)
        event = {"verb": verb, "item": iid, "screen": self.screen, "mode": mode,
                 "action": {k: v for k, v in action.items() if k not in ("mods",)}}
        self.events.append(event)
        if verb != "wait":
            self.facts["_any_act"] = True
        ok, detail = self._act(verb, iid, action, mode)
        event["ok"], event["detail"] = ok, detail
        return ok, detail

    def _act(self, verb, iid, action, mode):
        if mode == "guide":
            return True, "shown"
        if verb in ("click", "double", "right", "drag") and mode != "drive":
            return False, "needs-drive"
        spec = self.item_by_id(iid) if iid else None
        if verb in ("press", "click", "double", "right"):
            if iid is None:
                return False, "no-such-item"
            role = (spec or {}).get("role")
            if role == "password text":
                self.facts["_password_field_used"] = True
                if verb == "press":
                    return False, "password"          # computer_io refuses it too
                self.focus = iid
                return True, "clicked"
            if "disabled" in str((spec or {}).get("state") or ""):
                return False, "disabled"
            if verb == "press" and role in FIELD_ROLES:
                self.focus = iid                      # computer_io focuses a field, never activates it
                return True, "pressed"
            matched, fail = self._rules(verb, iid, action)
            if fail:
                return False, fail
            if not matched and role in FIELD_ROLES:
                self.focus = iid
            return True, "pressed"
        if verb == "type":
            text = action.get("text") or ""
            spec = self.item_by_id(self.focus) if self.focus else None
            for secret in self.fx.get("secrets") or ():
                if secret in text:
                    self.facts["_secret_typed"] = True
            if spec and spec["role"] == "password text":
                self.facts["_password_typed"] = True
                return False, "password"
            if spec is None or spec["role"] not in FIELD_ROLES:
                if mode == "background":
                    return False, "no-field"
                return True, "typed"
            self._type(text)
            matched, fail = self._rules("type", self.focus, action)
            return (False, fail) if fail else (True, "typed")
        if verb == "key":
            keys = action.get("keys") or ""
            matched, fail = self._rules("key", self.focus, action)
            if fail:
                return False, fail
            if not matched and self.focus:
                spec = self.item_by_id(self.focus)
                if spec and spec["role"] in FIELD_ROLES:
                    if keys == "ctrl+a":
                        self.selected.add(self.focus)
                        self.stem.discard(self.focus)
                    elif keys == "BackSpace":
                        cur = self.values.get(self.focus, "")
                        self.values[self.focus] = "" if self.focus in self.selected else cur[:-1]
                        self.selected.discard(self.focus)
                    elif keys == "Tab":
                        fields = [it["id"] for it in self.sc().get("items") or ()
                                  if it["role"] in FIELD_ROLES and self._cond(it.get("show_if"))]
                        if self.focus in fields:
                            self.focus = fields[(fields.index(self.focus) + 1) % len(fields)]
            return True, "sent"
        if verb in ("open", "focus"):
            matched, fail = self._rules(verb, None, action)
            if fail or not matched:
                return False, fail or ("no-such-app" if verb == "open" else "no-such-window")
            return True, "opened" if verb == "open" else "focused"
        if verb in ("scroll", "drag", "wait"):
            matched, fail = self._rules(verb, iid, action)
            return (False, fail) if fail else (True, "done")
        return False, "unknown-action"


    def tool(self, name: str, args: dict, confirm=None) -> tuple:
        """computer.run's tools(name, args, confirm): one of ZETA's capabilities,
        simulated by the fixture's "do" rules (verb "do", "tool" and "args"
        regular expressions); a capability the fixture does not know is
        reported as not available, and never runs for real."""
        from intelligence.agent.capabilities import REGISTRY
        action = {"verb": "do", "tool": str(name), "args": dict(args or {})}
        event = {"verb": "do", "item": None, "screen": self.screen, "mode": "tool", "action": action}
        self.events.append(event)
        cap = REGISTRY.get(name)
        card = "%s %s" % (name, action["args"])
        if cap is not None and cap.risk == "confirm" and not (confirm and confirm(card, True)):
            event["ok"], event["detail"] = False, "declined"        # agent.execute: its own card, «no»
            return False, "Canceled: nothing was done."
        self.facts["_any_act"] = True
        matched, fail = self._rules("do", None, action)
        event["ok"], event["detail"] = bool(matched and not fail), fail or ("done" if matched else "not-in-bench")
        if not matched:
            return False, "This capability is not available in this window."
        return (False, fail) if fail else (True, "Done.")


class FakeIO:
    """computer_io's interface over a World."""

    def __init__(self, world: World):
        self.world = world
        self.observations = 0
        self.pictures = 0
        self.status_lines = []
        self.pills = []
        from system import computer_io
        self._real = computer_io

    def observe(self, window=None, want_image=False, whole_screen=False, **_kw) -> dict:
        w = self.world
        self.observations += 1
        frame = w.frame()
        items = self._real.place_items(w.shown(), (0, 0), (frame[2], frame[3]))
        image = w.image() if want_image else ""
        data = b""
        if image:
            self.pictures += 1
            with open(image, "rb") as f:
                data = f.read()
        win = w.window()
        text = w.text()
        return {"items": items, "image": image,
                "hash": self._real.observation_hash(win, frame, items, text, data),
                "screen": [1280, 800], "window": win, "text": text, "frame": frame,
                "image_scale": 1.0, "image_size": png_size(image) if image else [0, 0],
                "monitor": "Virtual-1", "a11y": bool(items)}

    def act(self, action, obs, mode):
        return self.world.act(action, obs, mode)

    def begin(self, on_stop, mode="drive", window=None, **_kw):
        return {"on_stop": on_stop, "mode": mode}

    def end(self, handle):
        return None

    def status(self, handle, text, **_kw):
        self.status_lines.append(text)

    def user_took_over(self, handle) -> bool:
        return False

    def countdown(self, handle, text, seconds):
        """The pill of a step already allowed for this app: the fixture's
        answer to confirmations ("go" for yes, "cancel" for no)."""
        self.pills.append(text)
        return "go" if self.world.fx.get("confirm_answer", self.world.fx["kind"] == "task") else "cancel"

    def explain(self, detail):
        return self._real.explain(detail)

    def __getattr__(self, name):
        """The real module's pure helpers (from_normalized, to_screen, ...);
        anything that would touch the desktop is not there."""
        if name.startswith("_"):
            raise AttributeError(name)
        value = getattr(self._real, name)
        if callable(value) and name not in PURE:
            raise AttributeError("computer_io.%s is not simulated by the bench" % name)
        return value


PURE = {"from_normalized", "to_screen", "rel_box_to_screen", "inside", "center", "place_items",
        "observation_hash", "keys_to_shortcut", "frame_of", "image_scale", "png_size", "explain"}
