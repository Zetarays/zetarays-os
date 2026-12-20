# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — which ZETA items the right-click menus show.

One choice per item, for both menus: the desktop (zeta-desktop reads it at
every right-click) and Files (Thunar's custom actions, ~/.config/Thunar/uca.xml).
Settings › Desktop & Icons › Right-click Menus writes the choice to
~/.config/zeta/context-menu.json ({"quicklook": true, ...}) and rewrites the
user's uca.xml from the template, /etc/skel/.config/Thunar/uca.xml.

Rewriting uca.xml only touches ZETA's own actions, those of the template
that belong to an item below: the user's own actions, «Open Terminal Here»
and anything else stay exactly as they were, in their place. A ZETA action
already there is replaced in place by the template's; a missing one goes
after the action that precedes it in the template (else before the first
action). Rewriting twice gives the same file.

Before the choice is ever saved, it is read from uca.xml itself (an item is
on when one of its actions is there): an action the user removed in Files'
own editor stays off, and Settings shows the menus as they are.
"""
import json
import os
import re

from i18n import tr
from system import atomic_write, load_json

HOME = os.path.expanduser("~")
PATH = os.path.join(HOME, ".config/zeta/context-menu.json")
UCA = os.path.join(HOME, ".config/Thunar/uca.xml")
TEMPLATE = "/etc/skel/.config/Thunar/uca.xml"

ITEMS = ("quicklook", "text", "summarize", "share", "admin", "folder_colors")
# unique-id of a template action -> item: exact ids, then prefixes
_IDS = {"zeta-quicklook": "quicklook", "zeta-text-ocr": "text",
        "zeta-summarize": "summarize", "zeta-share": "share"}
_PREFIXES = (("zeta-admin-", "admin"), ("zeta-folder-color-", "folder_colors"))
_SUBMENU = "Folder Color"          # the template's submenu name (English)

_ACTION = re.compile(r"[ \t]*<action>.*?</action>[ \t]*\n?", re.S)
_UID = re.compile(r"<unique-id>\s*([^<]*?)\s*</unique-id>")
_PATTERNS = re.compile(r"<patterns>([^<]*)</patterns>")


def item_of(uid):
    """The item a ZETA action belongs to, or None (not a choice)."""
    if uid in _IDS:
        return _IDS[uid]
    return next((item for prefix, item in _PREFIXES if uid and uid.startswith(prefix)), None)


def actions(text):
    """uca.xml cut into pieces: [(unique-id, text)], where the id is None for
    the text between actions and "" for an action without one. Joining the
    texts gives the file back unchanged."""
    out, pos = [], 0
    for m in _ACTION.finditer(text):
        out.append((None, text[pos:m.start()]))
        uid = _UID.search(m.group(0))
        out.append((uid.group(1) if uid else "", m.group(0)))
        pos = m.end()
    out.append((None, text[pos:]))
    return out


def action_block(text, uid):
    """The whole <action> of `uid` in uca.xml text, with its line end; None
    when it is not there. What the login steps of Quick Look and of the
    administrator actions copy from the template."""
    return next((piece for u, piece in actions(text) if u == uid), None)


def from_uca(text):
    """The choices as uca.xml shows them: an item is on when one of its
    actions is there."""
    present = {item_of(uid) for uid, _t in actions(text) if uid}
    return {item: item in present for item in ITEMS}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def load(path=PATH, uca=UCA):
    """{item: bool} for every item (see the module text)."""
    saved = load_json(path)
    if isinstance(saved, dict):
        return {item: saved.get(item) is not False for item in ITEMS}
    text = _read(uca)
    if text is not None and "<actions>" in text:
        return from_uca(text)
    return dict.fromkeys(ITEMS, True)


def save(choices, path=PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    atomic_write(path, json.dumps({item: bool(choices.get(item, True)) for item in ITEMS},
                                  indent=1) + "\n")


def merge(text, template, choices, submenu=_SUBMENU):
    """uca.xml text with the ZETA actions the choices want (see the module
    text); None when text is not a custom actions file."""
    if "<actions>" not in text:
        return None
    order = [uid for uid, _b in actions(template) if uid]
    ours = {uid: block.replace("<submenu>%s</submenu>" % _SUBMENU, "<submenu>%s</submenu>" % submenu)
            for uid, block in actions(template)
            if item_of(uid) and choices.get(item_of(uid), True)}
    # every ZETA action in place: the current text, else dropped
    out = [(uid, ours.get(uid, piece)) for uid, piece in actions(text)
           if not (item_of(uid) and uid in order and uid not in ours)]
    # the missing ones after the action that comes before them in the template
    for i, uid in enumerate(order):
        if uid not in ours or any(u == uid for u, _p in out):
            continue
        before = set(order[:i])
        at = max((j + 1 for j, (u, _p) in enumerate(out) if u in before), default=None)
        if at is None:
            at = next((j for j, (u, _p) in enumerate(out) if u is not None), None)
        if at is None:
            tail = out[-1][1]
            if "</actions>" not in tail:
                return None
            head, _sep, rest = tail.partition("</actions>")
            out[-1:] = [(None, head), (uid, ours[uid]), (None, "</actions>" + rest)]
        else:
            out.insert(at, (uid, ours[uid]))
    return "".join(piece for _u, piece in out)


def apply_files(choices, uca=UCA, template=TEMPLATE):
    """Rewrite the user's uca.xml for the choices (a missing one starts from
    the template). True when the file changed."""
    tpl = _read(template)
    if tpl is None:
        return False
    text = _read(uca)
    new = merge(tpl if text is None else text, tpl, choices, tr("Folder Color"))
    if new is None or new == text:
        return False
    os.makedirs(os.path.dirname(uca), exist_ok=True)
    atomic_write(uca, new)
    return True


def summarizable(name, template=TEMPLATE):
    """True when «Ask ZETA to Summarize» reads this file: the same patterns
    as the action of Files (the template), the only list."""
    import fnmatch
    for uid, block in actions(_read(template) or ""):
        if uid == "zeta-summarize":
            m = _PATTERNS.search(block)
            return bool(m) and any(fnmatch.fnmatchcase(name, p) for p in m.group(1).split(";") if p)
    return False
