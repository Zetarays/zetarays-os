# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — the «New document» templates of Files and of the desktop.

The templates live in the user's Templates folder (XDG_TEMPLATES_DIR: its
name follows the language of the system). Files shows them under
right-click › Create Document and the desktop under right-click › New.

They are written at login (zeta-session, after xdg-user-dirs-update), not
copied from /etc/skel: /etc/skel cannot know the localized folder name, and
the file name is what Files shows, so each template is named in the user's
language when it is first written (tr("Text Document") + ".txt").

  text, markdown          always
  document, spreadsheet,  only when an installed app opens OpenDocument
  presentation            files (a template that opens nowhere is no help);
                          they appear at the first login after such an app
                          is installed

Each kind is written once: ~/.local/state/zeta/templates.json records it, so
a template the user deleted or renamed is never put back, and a file of the
same name already there is never overwritten. The OpenDocument files are
built here with zipfile (a stored «mimetype» first, as the format requires).
"""
import json
import os

from i18n import tr
from system import atomic_write, load_json, run

HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".local/state/zeta/templates.json")
ODF = "application/vnd.oasis.opendocument."
KINDS = ("text", "markdown", "document", "spreadsheet", "presentation")
EXTENSIONS = {"text": ".txt", "markdown": ".md", "document": ".odt",
              "spreadsheet": ".ods", "presentation": ".odp"}
OFFICE_TYPES = {"document": ODF + "text", "spreadsheet": ODF + "spreadsheet",
                "presentation": ODF + "presentation"}
LISTED_MAX = 30          # templates shown in the desktop's New menu

_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
       'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
       'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
       'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
       'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
       'office:version="1.2"')
_XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
_MANIFEST = (_XML + '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"'
             ' manifest:version="1.2">\n'
             ' <manifest:file-entry manifest:full-path="/" manifest:version="1.2"'
             ' manifest:media-type="{mime}"/>\n'
             ' <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>\n'
             ' <manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>\n'
             '</manifest:manifest>\n')
# a 16:9 slide, the size presentation apps use today
_SLIDE_STYLES = ('<office:automatic-styles><style:page-layout style:name="PM1">'
                 '<style:page-layout-properties fo:page-width="28cm" fo:page-height="15.75cm"'
                 ' style:print-orientation="landscape"/></style:page-layout></office:automatic-styles>'
                 '<office:master-styles><style:master-page style:name="Default"'
                 ' style:page-layout-name="PM1"/></office:master-styles>')


def names():
    """The file name (without extension) of each kind, in the user's language."""
    return {"text": tr("Text Document"), "markdown": tr("Markdown Document"),
            "document": tr("Document"), "spreadsheet": tr("Spreadsheet"),
            "presentation": tr("Presentation")}


def folder():
    """The Templates folder, or None when the user has none (xdg-user-dir
    answers the home folder itself: Files then shows no templates either)."""
    out = (run(["xdg-user-dir", "TEMPLATES"]) or "").strip()
    if not out or os.path.realpath(out) == os.path.realpath(HOME):
        return None
    return out


def odf_body(kind):
    """The office:body of an empty document of this kind."""
    if kind == "document":
        return "<office:text><text:p/></office:text>"
    if kind == "spreadsheet":
        from xml.sax.saxutils import escape
        sheet = escape(tr("Sheet1"), {'"': "&quot;"})
        return ('<office:spreadsheet><table:table table:name="%s"><table:table-column/>'
                '<table:table-row><table:table-cell/></table:table-row></table:table>'
                '</office:spreadsheet>' % sheet)
    return ('<office:presentation><draw:page draw:name="page1" draw:master-page-name="Default"/>'
            '</office:presentation>')


def write_odf(path, kind):
    """An empty OpenDocument file: the uncompressed «mimetype» entry first
    (how apps recognize the format), then the manifest, content and styles."""
    import zipfile                # only at login: the desktop lists templates without it
    mime = OFFICE_TYPES[kind]
    content = _XML + "<office:document-content %s><office:body>%s</office:body></office:document-content>\n" % (
        _NS, odf_body(kind))
    styles = _XML + "<office:document-styles %s>%s</office:document-styles>\n" % (
        _NS, _SLIDE_STYLES if kind == "presentation" else "")
    with zipfile.ZipFile(path, "x") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mime, compress_type=zipfile.ZIP_STORED)
        for name, data in (("META-INF/manifest.xml", _MANIFEST.format(mime=mime)),
                           ("content.xml", content), ("styles.xml", styles)):
            z.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)


def _data_dirs():
    home_data = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local/share")
    dirs = [home_data, os.path.join(home_data, "flatpak/exports/share")]
    dirs += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    dirs += ["/usr/share", "/var/lib/flatpak/exports/share"]
    return list(dict.fromkeys(d for d in dirs if d))


def handled_types(dirs=None):
    """MIME types that at least one installed app opens (mimeinfo.cache, kept
    up to date by update-desktop-database for packages and Flatpaks)."""
    found = set()
    for d in dirs or _data_dirs():
        try:
            with open(os.path.join(d, "applications", "mimeinfo.cache"), encoding="utf-8",
                      errors="replace") as f:
                for line in f:
                    mime, sep, apps = line.strip().partition("=")
                    if sep and apps.strip(";"):
                        found.add(mime)
        except OSError:
            continue
    return found


def _load_state(path):
    done = load_json(path, {}).get("seeded", [])
    return {k for k in done if k in KINDS}


def seed(target=None, state=STATE, types=None):
    """Write the templates not written yet (see the module text). Returns the
    kinds written now. Nothing happens without a Templates folder."""
    target = target or folder()
    if not target:
        return []
    done = _load_state(state)
    before = set(done)
    todo = [k for k in KINDS if k not in done]
    if not todo:
        return []
    if any(k in OFFICE_TYPES for k in todo) and types is None:
        types = handled_types()
    label, written = names(), []
    os.makedirs(target, exist_ok=True)
    for kind in todo:
        if kind in OFFICE_TYPES and OFFICE_TYPES[kind] not in types:
            continue                      # no app for it yet: tried at the next login
        path = os.path.join(target, label[kind].replace("/", "-") + EXTENSIONS[kind])
        try:
            if kind in OFFICE_TYPES:
                write_odf(path, kind)
            else:
                open(path, "x").close()
            written.append(kind)
        except FileExistsError:
            pass                          # the user's own file of that name: kept
        except OSError:
            continue
        done.add(kind)
    if done != before:
        os.makedirs(os.path.dirname(state), exist_ok=True)
        atomic_write(state, json.dumps({"seeded": sorted(done)}) + "\n")
    return written


def listing(target=None):
    """The templates for a New menu: [(label, path)], sorted by label; the
    label is the file name without its extension, as Files shows it."""
    target = target or folder()
    out = []
    try:
        with os.scandir(target or "") as entries:
            for e in entries:
                if not e.name.startswith(".") and e.is_file():
                    out.append((os.path.splitext(e.name)[0] or e.name, e.path))
    except OSError:
        return []
    return sorted(out, key=lambda x: x[0].casefold())[:LISTED_MAX]
