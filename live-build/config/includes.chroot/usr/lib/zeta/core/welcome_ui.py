# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's first start, in her window (5.0): the GTK side of core/firstrun.py.

`zeta-core --welcome` (zeta-greeting at the first login, or the user at any
time) opens ZETA mode and runs the steps of firstrun.Welcome: each step is
written as ZETA's answer, said aloud when a voice is installed and turned on,
and then, when a microphone works, ZETA listens once for the answer. Under
the answer: the field (name, town), the step's buttons, Back and Skip.
Typing in ZETA's own field answers the step too; Escape skips everything.

Nothing runs between steps: one recording per step (voice.Listener, given
up as soon as the step changes), the town looked up once in a thread.
"""
import subprocess
import sys
import threading
from datetime import datetime

from gi.repository import GLib, Gtk

from core import firstrun, greeting
from i18n import language, tr

LISTEN_WAIT = 10.0       # seconds of patience for the first word of an answer
NOW = datetime.now       # the tests put a fixed clock here


class WelcomeRun:
    def __init__(self, win):
        self.win = win
        self.machine = None
        self.box = None
        self.entry = None
        self.serial = 0
        self.listener = None
        self.voice = False
        self.microphone = False
        self._starting = False

    # ------------------------------------------------------------ state
    def active(self):
        return self._starting or (self.machine is not None and not self.machine.over)

    def start(self):
        """Open ZETA mode and begin (again, if it was shown already)."""
        self.win.enter_zeta_mode()
        if self.active():
            if self.machine is not None:
                self._show()
            return False
        self._starting = True
        threading.Thread(target=self._survey, daemon=True).start()
        return False

    def _survey(self):
        """What this computer has: a connection, looking online, a saved
        town, a microphone, a voice, the account's first name, ZETA's brain
        (the size still to download, "" when it is here)."""
        connected = online = place_saved = microphone = voice = False
        account = ""
        try:
            from system import network
            connected = bool(network.status().get("connected"))
        except Exception:  # noqa: BLE001 - unknown: offer the network page
            connected = False
        try:
            from intelligence import sources
            from intelligence.sources import places
            online = sources.online()
            place_saved = places.load() is not None
        except Exception:  # noqa: BLE001
            online = False
        try:
            from intelligence import voice as V
            microphone = V.available()
        except Exception:  # noqa: BLE001 - text only
            microphone = False
        try:
            from intelligence import speech
            voice = speech.available() and speech.enabled()
        except Exception:  # noqa: BLE001
            voice = False
        try:
            from intelligence import memory
            account = memory.said_name()[0] or memory.account_name()
        except Exception:  # noqa: BLE001
            account = ""
        brain_size = ""
        try:
            from intelligence import brain
            info = brain.offer()
            if info:
                brain_size = brain.gb(info["left"] or info["total"])
        except Exception as e:  # noqa: BLE001 - Settings › AI offers it too
            print("zeta welcome: brain: %s" % e, file=sys.stderr)
        steps = firstrun.plan(connected, online, place_saved, brain=bool(brain_size))
        GLib.idle_add(self._ready, steps, microphone, voice, account, brain_size)

    def _ready(self, steps, microphone, voice, account, brain_size=""):
        self._starting = False
        self.microphone, self.voice = microphone, voice
        self.machine = firstrun.Welcome(steps, language(), microphone, account, brain_size)
        self._show()
        return False

    # ------------------------------------------------------------- a step
    def _clear(self):
        box, self.box = self.box, None
        self.entry = None
        self.win._welcome_box = None
        if box is not None and box.get_parent() is not None:
            box.get_parent().remove(box)

    def _show(self):
        self.serial += 1
        self.stop_listening()
        self._clear()
        m = self.machine
        if m is None or m.over:
            return
        from intelligence import speech
        speech.stop()
        self.win.zeta.set_you("")
        self.win._say_zeta(m.text())
        in_mode = self.win.mode == "zeta"
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                      css_classes=["zeta-ask"] if in_mode else ["bubble", "zeta"])
        box.append(Gtk.Label(label=tr("Step {n} of {count}").format(n=m.number, count=m.count),
                             xalign=0, css_classes=["hint"]))
        if m.takes_text():
            self.entry = Gtk.Entry(placeholder_text=m.placeholder(), hexpand=True)
            self.entry.set_text(m.prefill())
            self.entry.connect("activate", lambda *_: self.click("next"))
            box.append(self.entry)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        if m.can_go_back():
            back = Gtk.Button(label=tr("Back"), css_classes=["zeta-outline"] if in_mode else [])
            back.connect("clicked", lambda *_: self.click("back"))
            row.append(back)
        skip = Gtk.Button(label=tr("Skip"), css_classes=["zeta-outline"] if in_mode else [],
                          tooltip_text=tr("Skip the introduction (Esc)"))
        skip.connect("clicked", lambda *_: self.click("skip"))
        row.append(skip)
        main = None
        for i, (key, label) in enumerate(reversed(m.buttons())):
            b = Gtk.Button(label=label)
            if i == len(m.buttons()) - 1:
                b.add_css_class("suggested-action")
                main = b
            elif in_mode:
                b.add_css_class("zeta-outline")
            b.connect("clicked", lambda _b, k=key: self.click(k))
            row.append(b)
        box.append(row)
        self.box = box
        self.win._welcome_box = box
        self.win._question_parent().append(box)
        GLib.idle_add(self.win._scroll_end)
        if self.entry is not None:
            self.entry.grab_focus()
            self.entry.set_position(-1)
        elif main is not None:
            main.grab_focus()
        serial = self.serial
        if self.voice and speech.say(m.spoken(), on_done=lambda: GLib.idle_add(self._listen, serial),
                                     lang=m.lang):
            self.win.set_state("replying")
        else:
            self._listen(serial)

    # ---------------------------------------------------------- answers
    def click(self, key):
        if self.machine is None or self.machine.over:
            return
        value = self.entry.get_text() if self.entry is not None else ""
        self._apply(self.machine.click(key, value))

    def typed(self, text):
        """Text from ZETA's own field while a step is shown: it answers the
        step. True when the welcome took it."""
        if not self.active() or self.machine is None:
            return False
        self.win._say_user(text)
        self._apply(self.machine.answer(text))
        return True

    def skip(self):
        if self.active():
            if self.machine is None:          # still starting: end it before it shows
                self._starting = False
                self.machine = firstrun.Welcome(["intro"])
            self._apply(self.machine.skip())

    def _apply(self, effects):
        for effect in effects:
            kind = effect[0]
            if kind == "name":
                self._save(lambda m: m.set_name(effect[1]))
            elif kind == "memory":
                self._save(lambda m: m.set_auto(effect[1]))
            elif kind == "wifi":
                # Settings must come to the front: a full-screen ZETA would cover it
                self.win.leave_zeta_mode()
                try:
                    subprocess.Popen(["zeta-settings", "network"], start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    pass
            elif kind == "brain":
                from intelligence import brain
                brain.start()
            elif kind == "town":
                self._look_up(effect[1])
            elif kind == "show":
                self._show()
            elif kind == "end":
                self._finish(effect[1])

    def _save(self, change):
        try:
            from intelligence.memory import Memory
            change(Memory())
        except Exception as e:  # noqa: BLE001 - the welcome goes on; Settings can do it later
            # said and logged, never lost in silence: else ZETA later does not
            # know the name and nothing tells why
            print("zeta welcome: could not save: %s" % e, file=sys.stderr)
            self.win._say_zeta(tr("I couldn't save that ({error}). You can set it later in Settings › AI.").format(
                error=e))

    def _look_up(self, town):
        """Only the town's name (and the language) is sent: places.geocode."""
        self.serial += 1
        self.stop_listening()
        if self.box is not None:
            self.box.set_sensitive(False)
        self.win.set_state("processing")
        self.win._say_zeta(tr("Looking for {town}…").format(town=town))
        lang = self.machine.lang

        def job():
            ok, label, problem, offline = False, "", "", False
            try:
                from intelligence.sources import places
                try:
                    found = places.geocode(town, lang)
                    places.save(found[0])
                    ok, label = True, found[0].label()
                except places.PlaceError as e:
                    problem, offline = str(e), e.kind == "offline"
            except Exception as e:  # noqa: BLE001
                problem, offline = str(e), True
            GLib.idle_add(self._town_done, ok, label, problem, offline)
        threading.Thread(target=job, daemon=True).start()

    def _town_done(self, ok, label, problem, offline):
        self.win.set_state("idle")
        if self.machine is not None:
            self._apply(self.machine.town_found(ok, label, problem, offline))
        return False

    def _finish(self, how):
        self.serial += 1
        self.stop_listening()
        self._clear()
        try:
            firstrun.mark_done(how)
            greeting.mark(NOW())
        except OSError:
            pass
        if how == "skipped":
            from intelligence import speech
            speech.stop()
            self.win._say_zeta(tr("All right: we'll get to know each other along the way. "
                                  "I'm here whenever you want."))
        self.win.set_state("idle")

    def closing(self):
        """The window closes in the middle: it counts as seen (once per user)."""
        if self.active():
            self.serial += 1
            self.stop_listening()
            try:
                firstrun.mark_done("closed")
                greeting.mark(NOW())
            except OSError:
                pass

    # ------------------------------------------------------- listening
    def stop_listening(self):
        listener, self.listener = self.listener, None
        if listener is not None:
            listener.stop()
            self.win._recording = False
            self.win._update_mic()

    def _listen(self, serial):
        if serial != self.serial or not self.microphone or not self.active() or self.machine.waiting:
            if serial == self.serial:
                self.win.set_state("idle")
            return False
        if self.win._talking() or self.win._busy:
            self.win.set_state("idle")
            return False                      # the microphone is someone else's now
        from intelligence import voice as V
        listener = V.Listener()
        self.listener = listener
        self.win._recording = True
        self.win._update_mic()
        self.win.set_state("listening")
        states = {"waiting": "listening", "hearing": "listening", "understanding": "processing"}

        def job():
            try:
                text = listener.listen(wait=LISTEN_WAIT, on_state=lambda st: GLib.idle_add(
                    self._listen_state, serial, states.get(st, "listening")))
            except V.MicrophoneError:
                text = None
            except Exception:  # noqa: BLE001
                text = None
            GLib.idle_add(self._heard, serial, text)
        threading.Thread(target=job, daemon=True).start()
        return False

    def _listen_state(self, serial, state):
        if serial == self.serial and self.listener is not None:
            self.win.set_state(state)
        return False

    def _heard(self, serial, text):
        if serial != self.serial:
            return False
        self.listener = None
        self.win._recording = False
        self.win._update_mic()
        self.win.set_state("idle")
        if text is None:
            self.microphone = False          # it failed once: clicks and typing from now on
            return False
        if text.strip() and self.active():
            self.win._say_user(text)
            self._apply(self.machine.answer(text))
        return False
