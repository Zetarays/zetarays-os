# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the text editor in the desktop's light or dark mode.

The light and dark buttons in GNOME Text Editor's own menu force the whole
app into a mode (org.gnome.TextEditor style-variant) different from the
desktop's. GTK then has to juggle two modes, and at every transition, also
when the window closes, the app redraws itself in the other mode: the
desktop flickers. A choice made there becomes the page color instead,
exactly like Settings › Appearance › Text Editor: a white or black page
(zeta-paper, zeta-night) with the app following the desktop.

watch() only connects to a GSettings signal: it runs inside a process that
already has a GLib main loop (zeta-minimize), so it costs no process of its
own. Until 5.0 it was a resident Python process (zeta-appearance
follow-editor), about 15-20 MB for one key.
"""
import os

SCHEMES = {"light": "zeta-paper", "dark": "zeta-night"}
SCHEMA = "org.gnome.TextEditor"
CHOICE = os.path.expanduser("~/.config/zeta/editor-theme")


def _remember(variant):
    from system import atomic_write
    os.makedirs(os.path.dirname(CHOICE), exist_ok=True)
    atomic_write(CHOICE, variant)


def watch():
    """Start following the editor's style-variant key. Returns the
    Gio.Settings object (keep a reference to it: the signal lives as long as
    the object), or None when the editor is not installed."""
    from gi.repository import Gio
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(SCHEMA, True) is None:
        return None
    settings = Gio.Settings.new(SCHEMA)

    def changed(s, _key):
        variant = s.get_string("style-variant")
        if variant in SCHEMES:
            _remember(variant)
            s.set_string("style-scheme", SCHEMES[variant])
            s.set_string("style-variant", "follow")

    settings.connect("changed::style-variant", changed)
    changed(settings, "style-variant")    # a forced mode left by an earlier session
    return settings
