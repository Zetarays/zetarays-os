# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › Voice: which voice reads ZETA's replies, how fast.

The choice is saved by intelligence.speech in ~/.config/zeta/speech.json and
applies from the next reply. "Listen" plays a sample sentence with the
current choice, so the user can decide by ear.

build_wake_group(): the "Hey ZETA" switch (intelligence/wake.py). Off by
default; the switch enables and starts, or disables and stops, the user unit
zeta-wake.service, in a thread (systemctl may take a moment).
"""
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from i18n_data import load  # noqa: E402
from intelligence import speech  # noqa: E402
from ui.page_tools import full_value  # noqa: E402

# language names in their own language
LANGUAGES = tuple(tuple(x) for x in load("voice_settings")["languages"])
SPEED_KEYS = ("slow", "normal", "fast")


def _listen_button(lang):
    b = Gtk.Button(icon_name="audio-volume-high-symbolic", valign=Gtk.Align.CENTER,
                   tooltip_text=tr("Listen"), css_classes=["flat"])

    def play(_b):
        if speech.speaking():
            speech.stop()
            return
        speech.say(speech.sample_sentence(lang), lang=lang)
    b.connect("clicked", play)
    return b


def build_group(toast):
    """The "Voice" group; toast(text) shows a confirmation."""
    g = Adw.PreferencesGroup(
        title=tr("Voice"),
        description=tr("How ZETA reads its replies aloud. Everything stays on this computer."))
    on = Adw.ComboRow(title=tr("ZETA speaks"),
                      subtitle=tr("Always: text and voice together. On request: a speaker button under each reply"),
                      model=Gtk.StringList.new([tr("Always"), tr("Only when I ask")]))
    on.set_selected(0 if speech.enabled() else 1)

    def toggled(w, _p):
        auto = w.get_selected() == 0
        try:
            speech.set_enabled(auto)
        except OSError as e:
            toast(tr("Choice not saved: {error}").format(error=e))
            return
        if not auto:
            speech.stop()
    on.connect("notify::selected", toggled)
    g.add(full_value(on))
    for lang, name in LANGUAGES:
        voices = speech.installed_voices(lang)
        if not voices:
            continue
        current = speech.chosen_voice(lang)
        if len(voices) == 1:
            # nothing to choose, but the voice can still be heard
            row = Adw.ActionRow(title=tr("Voice ({language})").format(language=name))
            row.add_suffix(Gtk.Label(label=speech.voice_label(voices[0]), css_classes=["dim-label"]))
            row.add_suffix(_listen_button(lang))
            g.add(row)
            continue
        row = Adw.ComboRow(title=tr("Voice ({language})").format(language=name),
                           model=Gtk.StringList.new([speech.voice_label(v) for v in voices]))
        row.set_selected(voices.index(current) if current in voices else 0)

        def choose(r, _p, lang=lang, voices=voices):
            i = r.get_selected()
            if 0 <= i < len(voices):
                try:
                    speech.set_voice(lang, voices[i])
                except OSError as e:
                    toast(tr("Choice not saved: {error}").format(error=e))
                    return
                speech.stop()
                toast(tr("Voice saved"))
        row.connect("notify::selected", choose)
        row.add_suffix(_listen_button(lang))
        g.add(full_value(row))

    labels = [tr("Slow"), tr("Normal"), tr("Fast")]
    speed_row = Adw.ComboRow(title=tr("Speaking Speed"), model=Gtk.StringList.new(labels))
    speed_row.set_selected(SPEED_KEYS.index(speech.speed()))

    def set_speed(r, _p):
        i = r.get_selected()
        if 0 <= i < len(SPEED_KEYS):
            try:
                speech.set_speed(SPEED_KEYS[i])
            except (OSError, ValueError) as e:
                toast(tr("Choice not saved: {error}").format(error=e))
                return
            toast(tr("Speed saved"))
    speed_row.connect("notify::selected", set_speed)
    g.add(speed_row)

    volumes = list(speech.VOLUMES)
    vol_row = Adw.ComboRow(title=tr("Voice Volume"),
                           subtitle=tr("Relative to the system volume"),
                           model=Gtk.StringList.new(["%d%%" % v for v in volumes]))
    vol_row.set_selected(volumes.index(speech.volume()))

    def set_volume(r, _p):
        i = r.get_selected()
        if 0 <= i < len(volumes):
            try:
                speech.set_volume(volumes[i])
            except (OSError, ValueError) as e:
                toast(tr("Choice not saved: {error}").format(error=e))
                return
            toast(tr("Volume saved"))
    vol_row.connect("notify::selected", set_volume)
    g.add(vol_row)
    return g


def build_wake_group(toast):
    """The "Hey ZETA" group: one switch, its subtitle says what the spotter
    is doing now (listening, paused and why, unavailable)."""
    from intelligence import voice, wake
    g = Adw.PreferencesGroup(
        title=tr("Hey ZETA"),
        description=tr("Start a conversation by saying her name, without touching anything. "
                       "The microphone is heard only on this computer."))
    row = Adw.SwitchRow(title=tr("Listen for \u201cHey ZETA\u201d"))
    on = wake.enabled()
    row.set_active(on)

    def refresh():
        row.set_subtitle(wake.describe(wake.read_state(), row.get_active()))
        return False

    if not voice.available() and not on:
        row.set_subtitle(voice.why_unavailable())
        row.set_sensitive(False)
    else:
        refresh()

    def done(want, ok, error):
        row.set_sensitive(True)
        if not ok:
            row.handler_block(handler)
            row.set_active(not want)
            row.handler_unblock(handler)
            toast(tr("Choice not saved: {error}").format(error=error))
        refresh()
        if ok and want:
            GLib.timeout_add_seconds(3, refresh)      # once: the spotter has loaded and says what it does
        return False

    def toggled(r, _p):
        r.set_sensitive(False)          # until systemctl has answered
        want = r.get_active()

        def work():
            ok, error = wake.set_enabled(want)
            GLib.idle_add(done, want, ok, error)
        threading.Thread(target=work, daemon=True).start()

    handler = row.connect("notify::active", toggled)
    g.add(row)
    return g
