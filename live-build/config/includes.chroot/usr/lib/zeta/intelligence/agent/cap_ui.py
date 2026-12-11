# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA Core 5.0: hands in the other apps (system/ui.py does the work over
the accessibility bus; nothing is guessed from pixels).

  press_ui          «press Save», «click Reload», «open the File menu»: the
                    button, menu, tab or link with that name, in the window
                    the user was looking at (the last one used before ZETA)
  press_ui_confirm  the same for a button that sends, buys, pays, deletes,
                    publishes...: always a confirmation first, which names
                    the button and the app (i18n-data/ui.json "danger")
  fill_ui           «write "Meeting" in the Subject field», «type hello in the
                    search field»: never in a password field; Undo puts the
                    old text back
  list_ui           «what can I press?»: the buttons and fields of the window

The window is reading.target_window(): the most recently used window on
screen that is not ZETA. Password prompts and the lock screen are never
touched ("never"). A name said in Italian is also tried in English for apps
shown in English ("synonyms"). What the user types in a field is never
written in actions.log (private).
"""
from __future__ import annotations

import os
import re
import subprocess
import unicodedata

from i18n import tr
from i18n_data import load

from .capabilities import Outcome, REGISTRY, capabilities

_W = load("ui")
_PRESS = re.compile(_W["press"], re.I)
_FILL = re.compile(_W["fill"], re.I)
_CONTROLS = re.compile(_W["controls"], re.I)
_DANGER = re.compile(_W["danger"], re.I)
_NEVER = re.compile(_W["never"], re.I)
SYNONYMS = _W["synonyms"]
LONG_TEXT = 300                  # a field with more text than this is never replaced, only added to
KEYS = _W["keys"]
_MEDIA = re.compile(_W["media"], re.I)
# key names that are also common button names: a key only when the user
# says the word "key" (ui.json: key_word); "press Home" in Firefox is its Home button
AMBIGUOUS_KEYS = set(_W["ambiguous_keys"])



def _q(name):
    """A name in the quotes of the interface language («Save» in Italian, “Save” in English)."""
    return tr("“{name}”").format(name=name)

def _plain(text):
    t = unicodedata.normalize("NFD", (text or "").replace("’", "'"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def understand(text: str):
    """[(capability, arguments)] for a request about the buttons and fields
    of the window in front, else None. The text to type keeps its case and
    its accents."""
    raw = unicodedata.normalize("NFC", " ".join((text or "").split()).strip(" .!?;"))
    if not raw:
        return None
    plain = _plain(raw)

    def joined(part):
        # «... in the address bar and then press enter»: two steps, not
        # a field called «bar and then press enter» (understanding._compound)
        from . import understanding as U
        return len(re.split(U._W["compound"], part.lower())) > 1
    if _CONTROLS.fullmatch(plain.lower()):
        return [("list_ui", {})]
    m = _FILL.fullmatch(plain)
    if m:
        got = {k[:-1] if k[-1].isdigit() else k: v for k, v in m.groupdict().items() if v}
        field, value = got.get("field", "").strip(), got.get("text", "")
        if field and value and not joined(field):
            # the value as written (accents kept): the same span of the original
            start, end = m.span([k for k, v in m.groupdict().items() if v and k.startswith("text")][0])
            return [("fill_ui", {"field": field, "text": raw[start:end] if len(raw) == len(plain) else value})]
    m = _PRESS.fullmatch(plain)
    if m:
        name = next((g for g in m.groups() if g), "").strip()
        if not name or len(name) > 60 or joined(name):
            return None
        key = KEYS.get(name.lower())
        said_key = re.search(_W["key_word"], plain, re.I)
        if key and (said_key or name.lower() not in AMBIGUOUS_KEYS):
            return [("press_key", {"key": key, "name": name})]
        if _MEDIA.fullmatch(name.lower()):
            return [("media_control", {"action": "play_pause"})]
        return [("press_ui_confirm" if _dangerous(name) else "press_ui", {"name": name})]
    return None


# ================================================================ helpers
def _dangerous(name) -> bool:
    """A button that sends, buys, pays, deletes...: compared without accents,
    with plain apostrophes (system/ui.py norm), like the names found."""
    from system import ui
    return bool(_DANGER.search(ui.norm(name)))


# the old text of a field ZETA wrote in, for its Undo: in memory only (it can
# be anything the user typed there), never in the journal on disk
_OLD_TEXT = {}
_OLD_KEEP = 20


def _keep_old(text: str) -> str:
    import uuid
    key = uuid.uuid4().hex[:12]
    _OLD_TEXT[key] = text
    while len(_OLD_TEXT) > _OLD_KEEP:
        _OLD_TEXT.pop(next(iter(_OLD_TEXT)))
    return key


def _screen_locked() -> bool:
    """The lock screen is not a window: keys typed now would go to its
    password field."""
    try:
        from .. import wake
        if os.path.exists(wake.screen_flag()):
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        return subprocess.run(["pgrep", "-x", "hyprlock"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _window():
    from .. import reading
    if _screen_locked():
        return "never"
    w = reading.target_window()
    if w and _NEVER.search("%s %s" % (w.get("class") or "", w.get("title") or "")):
        return "never"
    return w


def _app(w, r=None):
    if (r or {}).get("app"):
        return r["app"]
    try:
        from . import state as S
        a = S.app_of_window(w) if w else None
        if a is not None and a.name:
            return a.name
    except Exception:  # noqa: BLE001
        pass
    return (w or {}).get("class") or tr("the app")


def _names(name: str):
    from system import ui
    out = [name]
    alt = SYNONYMS.get(ui.norm(name))
    if alt and ui.norm(alt) != ui.norm(name):
        out.append(alt)
    return out


def _problem(r, w, what, name):
    err = r.get("error")
    app = _app(w, r)
    if err == "no-window":
        return tr("There's no window to work in: open the app, then ask me again.")
    if err in ("no-app", "unavailable", "timeout"):
        return tr("{app} doesn't show me its buttons and fields (a terminal or a game never does). "
                  "If it is Firefox or Thunderbird, close it and open it again.").format(app=app)
    if err == "not-found":
        near = ", ".join(_q(n) for n in (r.get("near") or [])[:10])
        if what == "field":
            msg = tr("I don't find a field “{name}” in {app}.").format(name=name, app=app)
        else:
            msg = tr("I don't find “{name}” in {app}.").format(name=name, app=app)
        return msg + (" " + tr("I see: {names}.").format(names=near) if near else "")
    if err == "password":
        return tr("That's a password field: type the password yourself, I never do.")
    if err == "disabled":
        return tr("“{name}” is grayed out in {app} right now.").format(name=r.get("name") or name, app=app)
    if err == "changed":
        return tr("The window changed in the meantime: ask me again.")
    if err == "read-only":
        return tr("I couldn't write in “{name}”: it doesn't accept text from me.").format(name=r.get("name") or name)
    return tr("{app} didn't do it.").format(app=app)


def _window_at(address):
    """The window with this Hyprland address, if it still exists."""
    from . import state as S
    return next((w for w in S.windows() if w.get("address") == address), None)


def _locate(args, command, key):
    """Finds the control (command "find" or "field") and keeps it in the
    arguments for the action; an Outcome when it can't. With "window" (an
    Undo) only that window, never the one in front now."""
    from system import ui
    if args.get("window"):
        w = _window_at(args["window"])
        if w is None:
            return Outcome(False, tr("That window is closed: there's nothing to undo."))
    else:
        w = _window()
    if w == "never":
        return Outcome(False, tr("I never touch password requests or the lock screen."))
    name = str(args.get(key) or "").strip()
    r = {"ok": False, "error": "no-window"}
    for n in _names(name):
        r = ui.call(command, w, name=n)
        if r.get("ok") or r.get("error") not in ("not-found",):
            break
    if not r.get("ok"):
        return Outcome(False, _problem(r, w, "field" if command == "field" else "button", name))
    args["_window"], args["_match"] = w, r
    return None


def _focus(w) -> bool:
    """Brings the window in front and waits until it really has the focus:
    a menu opened while the focus is still moving opens the wrong one (seen
    in Thunar: «Go» opened «File»). True when it is in front."""
    try:
        import time
        from . import state as S
        from .capabilities import _sel
        S.dispatch('hl.dsp.focus({ window = "%s" })' % _sel(w))
        S.wait(lambda: (S.active_window() or {}).get("address") == w.get("address"), 1.5)
        time.sleep(0.25)
    except Exception:  # noqa: BLE001 - a button is pressed through AT-SPI anyway
        pass
    return _in_front(w)


def _in_front(w) -> bool:
    """True when the window is the one keys go to now, and it is not a
    password request or the lock screen: checked right before typing."""
    try:
        from . import state as S
        a = S.active_window() or {}
    except Exception:  # noqa: BLE001
        return False
    if _NEVER.search("%s %s" % (a.get("class") or "", a.get("title") or "")) or _screen_locked():
        return False
    return bool(w) and a.get("address") == w.get("address")


def _not_in_front(w):
    return Outcome(False, tr("I couldn't bring {app} in front, so I typed nothing.").format(app=_app(w)))


# ================================================================ capabilities
def _check_press(args):
    es = _locate(args, "find", "name")
    if es is not None:
        return es
    found = args["_match"].get("name") or ""
    if _dangerous(found) and not _dangerous(str(args.get("name") or "")):
        return Outcome(False, tr("“{name}” needs your confirmation: say “press {name}” to do it.").format(name=found))
    return None


def _press(args):
    from system import ui
    w, m = args["_window"], args["_match"]
    _focus(w)
    r = ui.call("press", w, name=m.get("name"), path=m.get("path"))
    if not r.get("ok"):
        return Outcome(False, _problem(r, w, "button", m.get("name")))
    return Outcome(True, tr("I pressed “{name}” in {app}.").format(name=r.get("name"), app=_app(w, r)),
                   {"log": "pressed a button in %s" % _app(w, r)})


@capabilities("press_ui", "Presses a button, menu, tab or link by its name in the window the user is using.",
              {"name": "the name of the button, as the user said it"}, ["name"], check=_check_press)
def press_ui(args):
    return _press(args)


def _check_press_confirm(args):
    return _locate(args, "find", "name")


@capabilities("press_ui_confirm", "Presses a button that sends, buys, pays or deletes (always confirmed).",
              {"name": "the name of the button"}, ["name"], risk="confirm", check=_check_press_confirm,
              preview=lambda a: tr("Press “{name}” in {app}").format(
                  name=(a.get("_match") or {}).get("name") or a.get("name"), app=_app(a.get("_window"), a.get("_match"))))
def press_ui_confirm(args):
    return _press(args)


def _check_fill(args):
    if not args.get("text") and not args.get("restore"):
        return Outcome(False, tr("Tell me what to write."))
    return _locate(args, "field", "field")


@capabilities("fill_ui", "Writes a text in a field of the window the user is using (never a password).",
              {"field": "the field's name", "text": "what to write", "restore": "internal: Undo"},
              ["field"], check=_check_fill)
def fill_ui(args):
    import time
    from system import ui
    from . import state as S
    w, m = args["_window"], args["_match"]
    old = m.get("old") or ""
    if args.get("restore"):
        # an Undo: only if the field still holds exactly what ZETA wrote
        # (the user may have typed since), and with the text kept in memory
        if args.get("memo") not in _OLD_TEXT:
            return Outcome(False, tr("I can't undo this anymore."))
        if _digest(old) != str(args.get("expect") or ""):
            return Outcome(False, tr("The “{name}” field changed after I wrote in it: I left it as it is.").format(
                name=m.get("name")))
        args["text"] = _OLD_TEXT[args["memo"]]
    text = str(args.get("text") or "")
    # a whole message is never replaced: the text goes at its end (an Undo
    # always puts the old text back whole)
    appended = not args.get("restore") and len(old) > LONG_TEXT
    if not _focus(w):
        return _not_in_front(w)
    r = ui.call("focus", w, name=m.get("name"))
    if r.get("ok") and not _in_front(w):
        return _not_in_front(w)
    if r.get("ok"):
        # typed, like a keyboard: every app takes it as the user's own text
        if appended:
            S.run(["wtype", "-M", "ctrl", "-k", "End", "-m", "ctrl"], timeout=5)
            S.run(["wtype", "--", " " + text], timeout=30)
        else:
            S.run(["wtype", "-M", "ctrl", "a", "-m", "ctrl"], timeout=5)
            S.run(["wtype", "--", text] if text else ["wtype", "-k", "BackSpace"], timeout=30)
        time.sleep(0.3)
        after = ui.call("field", w, name=m.get("name"))
        now = after.get("old") or ""
        # the field is read back at most 2000 characters (system/ui.py)
        ok = after.get("ok") and (text[:FIELD_READ] in now if text else now == "")
        r = dict(after, ok=bool(ok), error=None if ok else "read-only")
    elif r.get("error") == "no-focus" and not appended:
        r = ui.call("fill", w, name=m.get("name"), text=text)
    if not r.get("ok"):
        return Outcome(False, _problem(r, w, "field", m.get("name")))
    data = {"log": "filled a field in %s" % _app(w, r)}
    if not appended and not args.get("restore"):
        # Undo puts the old text back, in this window, if the field still
        # holds what ZETA wrote; the old text stays in memory, not on disk
        written = (ui.call("field", w, name=m.get("name")).get("old") or "") if text else ""
        data["undo"] = {"capability": "fill_ui",
                        "arguments": {"field": m.get("name"), "restore": True, "memo": _keep_old(old),
                                      "window": w.get("address"), "expect": _digest(written)},
                        "label": tr("Undo")}
    if appended:
        msg = tr("I added it at the end of the “{name}” field of {app}.")
    elif text:
        msg = tr("I wrote it in the “{name}” field of {app}.")
    else:
        msg = tr("I emptied the “{name}” field of {app}.")
    return Outcome(True, msg.format(name=m.get("name"), app=_app(w, r)), data)


REGISTRY["fill_ui"].private = True          # what is typed in a field is the user's own
FIELD_READ = 2000                            # system/ui.py reads a field back at most this long


def _digest(text: str) -> str:
    """What the journal keeps of the written text: a hash, never the text."""
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


@capabilities("list_ui", "Lists the buttons and fields of the window the user is using.", {}, risk="read")
def list_ui(args):
    from system import ui
    w = _window()
    if w == "never":
        return Outcome(False, tr("I never touch password requests or the lock screen."))
    r = ui.call("controls", w)
    if not r.get("ok"):
        return Outcome(False, _problem(r, w, "button", ""))
    lines = []
    if r.get("buttons"):
        lines.append(tr("In {app} I can press: {names}.").format(
            app=_app(w, r), names=", ".join(_q(n) for n in r["buttons"][:25])))
    if r.get("fields"):
        lines.append(tr("Fields: {names}.").format(names=", ".join(_q(n) for n in r["fields"][:12])))
    if not lines:
        return Outcome(True, tr("{app} shows me no buttons right now.").format(app=_app(w, r)))
    lines.append(tr("Say, for example, “press {name}”.").format(name=(r.get("buttons") or r.get("fields"))[0]))
    return Outcome(True, "\n".join(lines))


@capabilities("press_key", "Presses a key (Enter, Esc, Tab, arrows, F1-F12) in the window the user is using.",
              {"key": "the key's name (Return, Escape, Tab, Up, F5...)"}, ["key"])
def press_key(args):
    from . import state as S
    key = str(args.get("key") or "")
    if key not in set(KEYS.values()):
        return Outcome(False, tr("I don't know the key “{name}”.").format(name=args.get("name") or key))
    w = _window()
    if w == "never":
        return Outcome(False, tr("I never touch password requests or the lock screen."))
    if not w:
        return Outcome(False, tr("There's no window to work in: open the app, then ask me again."))
    if not _focus(w):
        return _not_in_front(w)
    rc, _o, _e = S.run(["wtype", "-k", key], timeout=5)
    if rc != 0:
        return Outcome(False, tr("I couldn't press the key."))
    return Outcome(True, tr("I pressed {key} in {app}.").format(key=args.get("name") or key, app=_app(w)))
