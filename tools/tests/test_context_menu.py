#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the right-click menu choices (system/context_menu.py), the
«New document» templates (system/templates.py) and the Settings rows
(ui/context_menu_group.py): the user's own Files actions are kept, rewriting
is idempotent, the OpenDocument templates are valid files.

    python3 tools/tests/test_context_menu.py
"""
import json
import os
import sys
import tempfile
import zipfile
from xml.dom import minidom

HERE = os.path.dirname(os.path.abspath(__file__))
IC = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(IC, "usr", "lib", "zeta"))
from system import context_menu as C  # noqa: E402
from system import templates as T  # noqa: E402
from ui import context_menu_group as G  # noqa: E402

SKEL = os.path.join(IC, "etc", "skel", ".config", "Thunar", "uca.xml")
TEMPLATE = open(SKEL, encoding="utf-8").read()

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def ids(text):
    return [uid for uid, _t in C.actions(text) if uid is not None]


USER_ACTION = """<action>
\t<icon>gimp</icon>
\t<name>Edit in GIMP</name>
\t<unique-id>1702034567890123-1</unique-id>
\t<command>gimp %f</command>
\t<description></description>
\t<patterns>*.png</patterns>
\t<image-files/>
</action>
"""
ALL_ON = dict.fromkeys(C.ITEMS, True)

# --- the template: every ZETA action has an item, the terminal has none
tpl_ids = ids(TEMPLATE)
check("template pieces join back", "".join(t for _u, t in C.actions(TEMPLATE)) == TEMPLATE)
check("every item in the template", {C.item_of(u) for u in tpl_ids} - {None} == set(C.ITEMS))
check("terminal is not a choice", C.item_of("zeta-terminal-here") is None)
check("user id is not a choice", C.item_of("1702034567890123-1") is None)
check("template merged with itself, all on", C.merge(TEMPLATE, TEMPLATE, ALL_ON) == TEMPLATE)

# --- a 5.1 file with a user action in the middle and one at the end
user = TEMPLATE.replace("<action>\n\t<icon>zeta-text-capture</icon>",
                        USER_ACTION + "<action>\n\t<icon>zeta-text-capture</icon>", 1)
user = user.replace("</actions>", USER_ACTION.replace("-1<", "-2<").replace("GIMP", "Krita") + "</actions>")
off = dict(ALL_ON, admin=False, share=False)
once = C.merge(user, TEMPLATE, off)
twice = C.merge(once, TEMPLATE, off)
check("idempotent", once == twice)
check("user actions kept", "1702034567890123-1" in once and "1702034567890123-2" in once)
check("user actions unchanged", USER_ACTION in once)
check("admin removed", not any(u.startswith("zeta-admin-") for u in ids(once)), ids(once))
check("share removed", "zeta-share" not in ids(once))
check("others kept", {"zeta-quicklook", "zeta-text-ocr", "zeta-summarize",
                      "zeta-folder-color-red", "zeta-terminal-here"} <= set(ids(once)))
back = C.merge(once, TEMPLATE, ALL_ON)
check("turned on again: all template actions", set(tpl_ids) <= set(ids(back)))
check("turned on again: user actions still there",
      ids(back).count("1702034567890123-1") == 1 and ids(back).count("1702034567890123-2") == 1)
check("no duplicates", len(ids(back)) == len(set(ids(back))), ids(back))
check("off then on again: the 5.1 file back", C.merge(C.merge(TEMPLATE, TEMPLATE, off), TEMPLATE, ALL_ON) == TEMPLATE)
check("user file off then on again: back", back == user)
check("valid XML after merge", minidom.parseString(once.encode()) is not None)
check("still a well formed file all on", minidom.parseString(back.encode()) is not None)

# the user's terminal action (Thunar's own id) stays where it was, ZETA's
# actions go where the first one was
order = ids(once)
check("ZETA actions in template order",
      [u for u in order if C.item_of(u)] == [u for u in tpl_ids if C.item_of(u) and u in order])

# --- a file with no ZETA actions (Thunar's default): added before the first action
plain = ('<?xml version="1.0" encoding="UTF-8"?>\n<actions>\n' + USER_ACTION + "</actions>\n")
added = C.merge(plain, TEMPLATE, dict(ALL_ON, folder_colors=False))
check("added before the first action", ids(added)[0] == "zeta-quicklook" and ids(added)[-1] == "1702034567890123-1",
      ids(added))
check("added idempotent", C.merge(added, TEMPLATE, dict(ALL_ON, folder_colors=False)) == added)
empty = '<?xml version="1.0" encoding="UTF-8"?>\n<actions>\n</actions>\n'
check("empty actions file", "zeta-quicklook" in ids(C.merge(empty, TEMPLATE, ALL_ON)))
check("not a uca file", C.merge("garbage", TEMPLATE, ALL_ON) is None)

# --- submenu name in the user's language
loc = C.merge(TEMPLATE, TEMPLATE, ALL_ON, "Folder Colour")
check("submenu localized", "<submenu>Folder Color</submenu>" not in loc
      and loc.count("<submenu>Folder Colour</submenu>") == 6)
check("localized idempotent", C.merge(loc, TEMPLATE, ALL_ON, "Folder Colour") == loc)

# --- choices: read from uca.xml until saved, then from the file
with tempfile.TemporaryDirectory() as d:
    path, uca = os.path.join(d, "context-menu.json"), os.path.join(d, "uca.xml")
    check("no files: all on", C.load(path, uca) == ALL_ON)
    with open(uca, "w", encoding="utf-8") as f:
        f.write(once)
    derived = C.load(path, uca)
    check("derived from uca.xml", derived == off, derived)
    C.save(dict(ALL_ON, summarize=False), path)
    check("saved file wins", C.load(path, uca) == dict(ALL_ON, summarize=False))
    with open(path, "w") as f:
        json.dump({"admin": False, "future": 3, "share": "no"}, f)
    check("missing keys on, junk ignored", C.load(path, uca) == dict(ALL_ON, admin=False))
    with open(path, "w") as f:
        f.write("[1, 2")
    check("broken file: from uca.xml", C.load(path, uca) == off)

    # apply_files: rewrites, keeps user actions, second call changes nothing
    tpl_path = os.path.join(d, "skel-uca.xml")
    with open(tpl_path, "w", encoding="utf-8") as f:
        f.write(TEMPLATE)
    check("apply rewrites", C.apply_files(ALL_ON, uca, tpl_path) is True)
    check("apply idempotent", C.apply_files(ALL_ON, uca, tpl_path) is False)
    text = open(uca, encoding="utf-8").read()
    check("apply kept user actions", USER_ACTION in text)
    missing = os.path.join(d, "new", "uca.xml")
    check("missing uca.xml starts from template", C.apply_files(dict(ALL_ON, admin=False), missing, tpl_path)
          and not any(u.startswith("zeta-admin-") for u in ids(open(missing, encoding="utf-8").read())))
    check("no template: nothing", C.apply_files(ALL_ON, uca, os.path.join(d, "none")) is False)

    # summarize patterns come from the template
    check("summarizable pdf", C.summarizable("report.pdf", tpl_path))
    check("summarizable odt", C.summarizable("notes.odt", tpl_path))
    check("not summarizable png", not C.summarizable("photo.png", tpl_path))

# --- Settings rows: one per item, in order
check("rows cover the items", [r[0] for r in G.rows()] == list(C.ITEMS))

# --- templates
with tempfile.TemporaryDirectory() as d:
    target, state = os.path.join(d, "Templates"), os.path.join(d, "state", "templates.json")
    names = T.names()
    wrote = T.seed(target, state, types=set())
    check("no office app: text and markdown only", wrote == ["text", "markdown"], wrote)
    check("files named", sorted(os.listdir(target)) == sorted(
        [names["text"] + ".txt", names["markdown"] + ".md"]), os.listdir(target))
    check("second login: nothing", T.seed(target, state, types=set()) == [])
    os.remove(os.path.join(target, names["text"] + ".txt"))
    check("deleted template not put back", T.seed(target, state, types=set()) == []
          and not os.path.exists(os.path.join(target, names["text"] + ".txt")))
    # the user already has a Spreadsheet.ods of their own
    own = os.path.join(target, names["spreadsheet"] + ".ods")
    with open(own, "w") as f:
        f.write("mine")
    office = set(T.OFFICE_TYPES.values())
    wrote = T.seed(target, state, types=office)
    check("office app installed: office templates", wrote == ["document", "presentation"], wrote)
    check("user file not overwritten", open(own).read() == "mine")
    check("all recorded", json.load(open(state))["seeded"] == sorted(T.KINDS))
    for kind in ("document", "presentation"):
        path = os.path.join(target, names[kind] + T.EXTENSIONS[kind])
        with zipfile.ZipFile(path) as z:
            first = z.infolist()[0]
            check(kind + ": mimetype first", first.filename == "mimetype")
            check(kind + ": mimetype stored", first.compress_type == zipfile.ZIP_STORED and not first.extra)
            check(kind + ": mimetype value", z.read("mimetype").decode() == T.OFFICE_TYPES[kind])
            check(kind + ": zip test", z.testzip() is None)
            manifest = minidom.parseString(z.read("META-INF/manifest.xml"))
            listed = {e.getAttribute("manifest:full-path") for e in manifest.getElementsByTagName("manifest:file-entry")}
            check(kind + ": manifest lists files", listed == {"/", "content.xml", "styles.xml"}, listed)
            for part in ("content.xml", "styles.xml"):
                check(kind + ": " + part + " parses", minidom.parseString(z.read(part)) is not None)
    sheet = os.path.join(d, "s.ods")
    T.write_odf(sheet, "spreadsheet")
    with zipfile.ZipFile(sheet) as z:
        body = minidom.parseString(z.read("content.xml"))
        check("spreadsheet has a sheet", len(body.getElementsByTagName("table:table")) == 1)
    try:
        T.write_odf(sheet, "spreadsheet")
        check("write_odf never overwrites", False)
    except FileExistsError:
        check("write_odf never overwrites", True)

    listed = T.listing(target)
    check("listing sorted labels", [x[0] for x in listed] == sorted((x[0] for x in listed), key=str.casefold))
    check("listing hides extensions", all("." not in label for label, _p in listed), listed)
    open(os.path.join(target, ".hidden"), "w").close()
    os.mkdir(os.path.join(target, "folder"))
    check("listing skips hidden and folders", len(T.listing(target)) == len(listed))
    check("listing of nothing", T.listing(os.path.join(d, "none")) == [])

    # mimeinfo.cache
    apps = os.path.join(d, "share", "applications")
    os.makedirs(apps)
    with open(os.path.join(apps, "mimeinfo.cache"), "w") as f:
        f.write("[MIME Cache]\napplication/vnd.oasis.opendocument.text=libreoffice-writer.desktop;\n"
                "application/vnd.oasis.opendocument.spreadsheet=\n")
    found = T.handled_types([os.path.join(d, "share"), os.path.join(d, "missing")])
    check("mimeinfo.cache read", found == {"application/vnd.oasis.opendocument.text"}, found)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
