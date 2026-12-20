# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: the live captions bar (GTK 4, layer shell).

A small bar at the bottom of the screen, above every window (full-screen
videos too: it is an overlay layer, not a window), that never takes the
keyboard. It shows two lines of what the computer is playing, in a large
readable font with a stripe in the accent color. It can be dragged anywhere
(the place is remembered); the button with the language switches between the
installed speech models; the close button turns the captions off, like
Super + C.

The bar starts the listener (`zeta-captions --listen`, nice 10) and reads its
events. When the listener ends because nothing played for 30 s, the bar
waits for an event of PipeWire (`pw-dump --monitor`: a program started
playing) and starts it again. A click on the bar while it waits starts the
listener at once. Started by usr/libexec/zeta-captions after
popup.preload_layer_shell().

With translation on (Settings › Accessibility, or the voice), each finished
sentence is shown dimmed until its translation by the local model arrives,
then the translation takes its place. `zeta-captions --reload` (SIGUSR1)
makes the bar read its settings again.
"""
from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from i18n import system_language, tr  # noqa: E402
from intelligence import captions as C  # noqa: E402
from ui import accent, popup  # noqa: E402

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS  # noqa: E402
except (ValueError, ImportError):
    LS = None

APP_ID = "org.zetarays.Captions"
NAMESPACE = "zeta-captions"
MAX_WIDTH = 1000                 # px of the bar at most
SHARE = 0.7                      # ... and at most this part of the screen width
SIDE = 112                       # px of the bar that are not text (stripe, buttons, padding)
ERROR_SECONDS = 6
PENDING_ALPHA = "55%"            # the original words while their translation is on its way

CSS = """
window.zeta-captions { background: transparent; }
.zc-bar { background: rgba(0, 0, 0, 0.74); border-radius: 14px; padding: 8px 10px 8px 0;
          box-shadow: 0 4px 14px rgba(0, 0, 0, 0.35); }
.zc-stripe { min-width: 4px; border-radius: 4px; margin: 2px 12px 2px 8px; background: @zc_accent; }
.zc-line { font-family: "Roboto", sans-serif; font-size: 22px; font-weight: 500; color: #FFFFFF;
           text-shadow: 0 1px 2px rgba(0, 0, 0, 0.8); }
.zc-line.zc-old { color: rgba(255, 255, 255, 0.82); }
.zc-status { font-family: "Roboto", sans-serif; font-size: 14px; color: rgba(255, 255, 255, 0.72); }
button.zc-button { min-width: 30px; min-height: 26px; padding: 0 6px; border-radius: 8px; border: none;
                   box-shadow: none; background: rgba(255, 255, 255, 0.10); color: #FFFFFF; }
button.zc-button:hover { background: rgba(255, 255, 255, 0.20); }
button.zc-lang { background: @zc_accent; font-family: "Roboto", sans-serif; font-weight: 700;
                 font-size: 12px; color: @zc_accent_ink; }
button.zc-lang:hover { background: shade(@zc_accent, 1.15); }
.zc-bar.zc-moving { box-shadow: 0 0 0 2px @zc_accent, 0 4px 14px rgba(0, 0, 0, 0.35); }
"""


try:
    _PRCTL = ctypes.CDLL(None).prctl          # looked up now: nothing is loaded in the child
except (OSError, AttributeError):
    _PRCTL = None


def _die_with_parent():
    """In the child, before exec: it ends when the bar ends, even if the bar
    is killed (prctl PR_SET_PDEATHSIG = 1)."""
    if _PRCTL is not None:
        _PRCTL(1, signal.SIGTERM, 0, 0, 0)


def _focused_connector() -> str | None:
    try:
        out = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, timeout=3).stdout
        for m in json.loads(out or "[]"):
            if m.get("focused"):
                return m.get("name")
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        pass
    return None


def markup(runs) -> str:
    """Pango markup of one line of [(text, pending)] runs: the words still
    waiting for their translation dimmed."""
    out = []
    for text, pending in runs:
        t = GLib.markup_escape_text(text)
        out.append('<span alpha="%s">%s</span>' % (PENDING_ALPHA, t) if pending else t)
    return "".join(out)


class Child:
    """A child process whose stdout is read in the main loop, line by line or
    chunk by chunk; on_data(bytes) for each read, on_end(returncode) once."""

    def __init__(self, cmd, on_data, on_end):
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, preexec_fn=_die_with_parent)
        self.on_data, self.on_end = on_data, on_end
        self.stopped = False
        fd = self.proc.stdout.fileno()
        os.set_blocking(fd, False)
        self.watch = GLib.unix_fd_add_full(GLib.PRIORITY_DEFAULT, fd,
                                           GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
                                           self._ready)

    def _ready(self, fd, _cond):
        while True:
            if self.stopped:
                return False         # stopped by on_data: the fd may already belong to another pipe
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                return True
            except OSError:
                data = b""
            if not data:
                self.watch = None
                self._finish()
                return False
            self.on_data(data)

    def _finish(self):
        p = self.proc
        try:
            p.stdout.close()
        except OSError:
            pass
        try:
            code = p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            code = p.wait()
        cb, self.on_end = self.on_end, None
        if cb:
            cb(code)

    def stop(self):
        """End it without calling on_end."""
        self.stopped = True
        self.on_end = None
        if self.watch is not None:
            GLib.source_remove(self.watch)
            self.watch = None
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        except OSError:
            pass
        try:
            self.proc.stdout.close()
        except OSError:
            pass


class Bar(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=tr("Live captions"), decorated=False,
                         css_classes=["zeta-captions"])
        self.app = app
        self.cfg = C.load_config()
        self.available = C.available_languages()
        self.lang = C.source_language(self.cfg, system_language(), self.available)
        self.target = C.translation_target(self.cfg, self.lang, system_language())
        self.listener = self.watcher = None
        self.buffer = b""
        self.batches = self.playback = None
        self.clear_timer = None
        self.layer = bool(LS and LS.is_supported())
        self.monitor = self._monitor()          # the screen in front when the captions start
        self.width = self._bar_width()

        bar = Gtk.Box(css_classes=["zc-bar"])
        self.bar = bar
        bar.append(Gtk.Box(css_classes=["zc-stripe"]))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        # the lines are already cut to the bar's width (captions.wrap); the
        # ellipsis only guards the width of the bar against a measuring error
        self.rows = [Gtk.Label(xalign=0, css_classes=["zc-line", "zc-old"], single_line_mode=True,
                               ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True),
                     Gtk.Label(xalign=0, css_classes=["zc-line"], single_line_mode=True,
                               ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True)]
        self.status = Gtk.Label(xalign=0, css_classes=["zc-status"], wrap=True, max_width_chars=1,
                                hexpand=True)
        for w in self.rows + [self.status]:
            text.append(w)
        bar.append(text)
        side = Gtk.Box(spacing=6, valign=Gtk.Align.START, margin_start=10)
        self.lang_button = Gtk.Button(css_classes=["zc-button", "zc-lang"],
                                      tooltip_text=tr("Language of the captions: click to change it"))
        self.lang_button.connect("clicked", lambda *_: self.switch_language())
        side.append(self.lang_button)
        close = Gtk.Button(icon_name="window-close-symbolic", css_classes=["zc-button"],
                           tooltip_text=tr("Turn off live captions (Super + C)"))
        close.connect("clicked", lambda *_: self.app.quit())
        side.append(close)
        bar.append(side)
        bar.set_size_request(self.width, -1)
        self.set_child(bar)
        self.captions = C.Captions(self.width - SIDE, self._measure)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        text.add_controller(drag)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self._nudge())
        text.add_controller(click)
        self._moving = False
        self._moved = False

        if self.layer:
            LS.init_for_window(self)
            LS.set_namespace(self, NAMESPACE)
            LS.set_layer(self, LS.Layer.OVERLAY)
            LS.set_keyboard_mode(self, LS.KeyboardMode.NONE)
            LS.set_exclusive_zone(self, 0)
            if self.monitor is not None:
                LS.set_monitor(self, self.monitor)
            LS.set_anchor(self, LS.Edge.BOTTOM, True)
            LS.set_anchor(self, LS.Edge.LEFT, True)
            self.left, self.bottom = self._place()
            LS.set_margin(self, LS.Edge.LEFT, self.left)
            LS.set_margin(self, LS.Edge.BOTTOM, self.bottom)
        self.show_lang()
        self.say(tr("Live captions: getting ready…"))

    # ------------------------------------------------------------ geometry
    def _monitor(self):
        monitors = Gdk.Display.get_default().get_monitors()
        name = _focused_connector()
        first = monitors.get_item(0) if monitors.get_n_items() else None
        for i in range(monitors.get_n_items()):
            m = monitors.get_item(i)
            if name and m.get_connector() == name:
                return m
        return first

    def _screen(self):
        m = self.monitor
        if m is None:
            return 1280, 800
        g = m.get_geometry()
        return g.width, g.height

    def _bar_width(self):
        w, _h = self._screen()
        return int(min(MAX_WIDTH, w * SHARE))

    def _place(self):
        w, h = self._screen()
        left = int(self.cfg["x"] * w - self.width / 2)
        left = max(0, min(left, w - self.width))
        bottom = max(0, min(int(self.cfg["bottom"]), h - 60))
        return left, bottom

    def _measure(self, s):
        return self.rows[1].create_pango_layout(s).get_pixel_size()[0]

    # ------------------------------------------------------------- dragging
    def _drag_begin(self, *_a):
        self._moved = False

    def _drag_update(self, _g, dx, dy):
        if not self.layer or self._moving or (abs(dx) < 3 and abs(dy) < 3):
            return
        # the offset is measured from where the drag started inside the bar,
        # which moves with it: adding it to the margins keeps the pointer on
        # the same spot of the bar. One move per frame, so that no event
        # measured before the last move is added twice.
        w, h = self._screen()
        self.left = int(max(0, min(self.left + dx, w - self.width)))
        self.bottom = int(max(0, min(self.bottom - dy, h - 60)))
        LS.set_margin(self, LS.Edge.LEFT, self.left)
        LS.set_margin(self, LS.Edge.BOTTOM, self.bottom)
        self._moving = self._moved = True
        self.bar.add_css_class("zc-moving")
        GLib.timeout_add(20, self._moved_done)

    def _moved_done(self):
        self._moving = False
        return False

    def _drag_end(self, *_a):
        self.bar.remove_css_class("zc-moving")
        if not self._moved:
            return
        w, _h = self._screen()
        self.cfg["x"] = round((self.left + self.width / 2) / max(1, w), 4)
        self.cfg["bottom"] = self.bottom
        self._save()

    def _save(self):
        try:
            C.save_config(self.cfg)
        except OSError:
            pass

    # ------------------------------------------------------------- showing
    def say(self, status):
        """No captions: one small line saying what the bar is doing."""
        for r in self.rows:
            r.set_visible(False)
        self.status.set_text(status)
        self.status.set_visible(True)

    def show_lines(self):
        lines = self.captions.lines()
        if not lines:
            self.say(self.waiting_text())
            return
        self.status.set_visible(False)
        runs = self.captions.runs()
        shown = [[]] * (2 - len(runs)) + runs
        for row, line in zip(self.rows, shown):
            row.set_markup(markup(line))
            row.set_visible(bool(line))
        self._schedule_clear()

    def waiting_text(self):
        if self.listener is not None:
            return tr("Live captions: listening to what the computer plays")
        return tr("Live captions: waiting for sound")

    def _schedule_clear(self):
        if self.clear_timer:
            GLib.source_remove(self.clear_timer)
        self.clear_timer = GLib.timeout_add(int(self.captions.hold * 1000) + 50, self._clear_due)

    def _clear_due(self):
        self.clear_timer = None
        if self.captions.clear_after(time.monotonic()):
            self.show_lines()
        elif self.captions.changed_at is not None:
            self._schedule_clear()       # still being said: look again later
        return False

    def show_lang(self):
        label = (self.lang or "?").upper()
        if self.target:
            label += " → " + self.target.upper()
        self.lang_button.set_label(label)
        self.lang_button.set_visible(len(self.available) > 1 or bool(self.target))

    # ------------------------------------------------------------ listener
    def start_listener(self):
        if self.listener is not None:
            return
        self.stop_watcher()
        if not self.lang:
            self.fail(tr("The speech model for this language is missing."))
            return
        self.buffer = b""
        try:
            self.listener = Child(C.listener_command(self.lang, translate=self.target),
                                  self._listener_data, self._listener_end)
        except OSError as e:
            self.fail(str(e))
            return
        if not self.captions.lines():
            self.say(tr("Live captions: getting ready…"))

    def _listener_data(self, data):
        self.buffer += data
        *lines, self.buffer = self.buffer.split(b"\n")
        now = time.monotonic()
        for line in lines:
            e = C.parse_event(line)
            if "partial" in e:
                self.captions.partial_text(e["partial"], now, pending=bool(self.target))
                self.show_lines()
            elif "final" in e:
                self.captions.final(e["final"], now, e.get("id"), bool(e.get("pending")))
                self.show_lines()
            elif "translation" in e:
                self.captions.translated(e.get("ids") or [], e["translation"], now)
                self.show_lines()
            elif "untranslated" in e:
                # the local model didn't answer: the captions go on in the original
                self.captions.untranslated(e["untranslated"], now)
                if "error" in e:
                    self.lang_button.set_tooltip_text(
                        tr("The translation isn't available: the local AI model didn't answer."))
                self.show_lines()
            elif "ready" in e:
                if not self.captions.lines():
                    self.say(self.waiting_text())
            elif "error" in e:
                self.fail(e["error"])

    def _listener_end(self, _code):
        self.listener = None
        self._no_more_translations()
        self.captions.partial_text("", time.monotonic())
        self.show_lines()
        if self.failed:
            return
        self.start_watcher()
        if not self.captions.lines():
            self.say(self.waiting_text())

    def stop_listener(self):
        if self.listener is not None:
            self.listener.stop()
            self.listener = None
            self._no_more_translations()

    def _no_more_translations(self):
        """The listener is gone: what still waited for its translation is
        shown as it was said."""
        waiting = {w[1] for w in self.captions.done if w[2]}
        if waiting:
            self.captions.untranslated(waiting, time.monotonic())

    # ------------------------------------------------------------- watcher
    def start_watcher(self):
        cmd = C.watcher_command()
        if self.watcher is not None or not cmd:
            return
        self.batches, self.playback = C.Batches(), C.Playback()
        try:
            self.watcher = Child(cmd, self._watcher_data, self._watcher_end)
        except OSError:
            self.watcher = None

    def _watcher_data(self, data):
        for batch in self.batches.feed(data):
            if self.playback.update(batch):
                self.start_listener()        # stops the watcher first
                return

    def _watcher_end(self, _code):
        self.watcher = None                  # PipeWire went away: a click on the bar retries

    def stop_watcher(self):
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher = None

    def _nudge(self):
        if not self._moved and self.listener is None and not self.failed:
            self.start_listener()

    # --------------------------------------------------------------- other
    failed = False

    def fail(self, text):
        self.failed = True
        self.stop_listener()
        self.stop_watcher()
        self.captions.clear()
        self.say(text)
        GLib.timeout_add_seconds(ERROR_SECONDS, lambda: self.app.quit() or False)

    def switch_language(self):
        new = C.next_language(self.lang, self.available)
        if new == self.lang:
            return
        self.lang = new
        self.cfg["language"] = new
        self._save()
        self.target = C.translation_target(self.cfg, new, system_language())
        self.show_lang()
        self.captions.clear()
        if self.listener is not None:
            self.stop_listener()
            self.start_listener()
        else:
            self.say(self.waiting_text())

    def reload(self):
        """Settings › Accessibility or the voice changed the translation."""
        self.cfg = C.load_config()
        lang = C.source_language(self.cfg, system_language(), self.available) or self.lang
        target = C.translation_target(self.cfg, lang, system_language())
        if (lang, target) == (self.lang, self.target):
            return
        if lang != self.lang:
            self.captions.clear()
        self.lang, self.target = lang, target
        self.lang_button.set_tooltip_text(tr("Language of the captions: click to change it"))
        self.show_lang()
        if self.listener is not None:
            self.stop_listener()
            self.start_listener()

    def shutdown(self):
        self.stop_listener()
        self.stop_watcher()


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.bar = None
        self.provider = None
        self.watchers = []

    def do_startup(self):
        Gtk.Application.do_startup(self)
        popup.clean_env()
        self.provider = Gtk.CssProvider()
        self._accent(None)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        popup.load_css(CSS)
        self.watchers = accent.follow(self._accent)
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_reload)

    def _accent(self, _rgb):
        r, g, b = accent.color_rgb()
        ink = "#111111" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.6 else "#FFFFFF"
        self.provider.load_from_string("@define-color zc_accent %s; @define-color zc_accent_ink %s;"
                                       % (accent.color_hex(), ink))

    def _on_signal(self):
        self.quit()
        return GLib.SOURCE_REMOVE

    def _on_reload(self):
        if self.bar is not None:
            self.bar.reload()
        return GLib.SOURCE_CONTINUE

    def do_activate(self):
        if self.bar is None:
            self.bar = Bar(self)
        self.bar.present()
        self.bar.start_listener()

    def do_shutdown(self):
        if self.bar is not None:
            self.bar.shutdown()
        Gtk.Application.do_shutdown(self)


def main():
    return App().run(["zeta-captions"])
