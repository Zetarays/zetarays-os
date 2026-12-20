# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings › Desktop & Icons › Right-click Menus: which ZETA items the
desktop and Files show (system/context_menu.py). A switch is saved at once;
the desktop reads the choice at its next right-click, Files when it next
reads its actions (uca.xml).

The texts are pure data (tested without GTK); GTK is imported only when the
group is built.
"""
import threading

from i18n import tr
from system import context_menu

_LOCK = threading.Lock()


def rows():
    """(item, title, subtitle) in the order of the menus."""
    return [
        ("quicklook", tr("Quick Look"), tr("A quick preview of a file, also with Space. Desktop and Files")),
        ("text", tr("Copy Text from Image"),
         tr("Reads the text in images and PDFs, on this computer. Desktop and Files")),
        ("summarize", tr("Ask ZETA to Summarize"),
         tr("ZETA reads a document and sums it up, on this computer. Desktop and Files")),
        ("share", tr("Share with ZETA Share"),
         tr("Sends files to a nearby phone or computer. Desktop and Files")),
        ("admin", tr("Administrator actions"),
         tr("Paste, open, delete and change items in system folders such as /opt. Files only")),
        ("folder_colors", tr("Folder Color"), tr("Colors a folder to find it at a glance. Desktop and Files")),
    ]


def _store(choices):
    """Save and rewrite Files' actions (in a thread): always the latest
    choices, even when two switches were flipped quickly."""
    with _LOCK:
        latest = dict(choices)
        context_menu.save(latest)
        context_menu.apply_files(latest)


def group():
    import gi
    gi.require_version("Adw", "1")
    from gi.repository import Adw
    from ui.page_tools import bg, toast

    choices = context_menu.load()
    g = Adw.PreferencesGroup(
        title=tr("Right-click Menus"),
        description=tr("The ZETA items of the right-click menu on the desktop and in Files. "
                       "Your own Files actions are kept."))

    def done(error):
        if isinstance(error, Exception):
            toast(g, tr("Not saved: {error}").format(error=error))

    def changed(row, _p, item):
        choices[item] = row.get_active()
        bg(lambda: _store(choices), done)

    for item, title, subtitle in rows():
        row = Adw.SwitchRow(title=title, subtitle=subtitle, active=choices[item])
        row.connect("notify::active", changed, item)
        g.add(row)
    return g
