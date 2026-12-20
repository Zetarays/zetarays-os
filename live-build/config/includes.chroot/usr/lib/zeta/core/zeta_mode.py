# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA mode: the full-screen view of ZETA's window (5.0).

The same window as the compact one (usr/local/bin/zeta-core), shown full
screen: ZETA's face over the whole black stage (its middle where the
pyramid's place is, the light free to go anywhere around it), "ZETA" and what
she is doing under it, the person's last sentence in a pill, her answer in
large type, and a field to type at the bottom. Left column: what ZETA
opened in this session. Right column: what ZETA did, with Undo. Top right:
the network chip and the microphone chip.

Nothing here runs by itself: the window draws the face and the small
voice bars while they are in view (zeta-core _fps), and the columns are
refreshed by the window after each turn and after an undo.
The decisions that need no widget are in core/screen.py.
"""
import math
import os
import re

from gi.repository import Gio, GLib, Gtk, Pango

from core import opened, screen
from core.face_view import FaceView
from i18n import tr

LOGO = "/usr/share/zeta/brand/zeta-logo-white.svg"

# ZETA mode is a black stage in both themes: its colors are its own; the
# accent comes from the theme (@accent).
CSS = """
.zeta-stage { background: #000000; color: #F2F2F5; }
.zeta-brand { font-size: 13px; font-weight: 700; letter-spacing: 0.32em; }
.zeta-chip { border: 1px solid rgba(255,255,255,0.16); border-radius: 999px;
             padding: 6px 14px; background: rgba(255,255,255,0.03); }
.zeta-chip label { font-size: 13px; color: rgba(242,242,245,0.86); }
.zeta-dot { min-width: 8px; min-height: 8px; border-radius: 4px; background: #3DD68C; }
.zeta-dot.online { background: #F5A524; }
.zeta-dot.mic { background: #E5484D; }
.zeta-dot.guest { background: #7C3AED; }
.zeta-chip.online { border-color: rgba(245,165,36,0.45); }
.zeta-column-head { font-size: 12px; font-weight: 700; letter-spacing: 0.2em;
                    color: rgba(242,242,245,0.55); margin-bottom: 12px; }
.zeta-card { background: rgba(22,22,26,0.82); border: 1px solid rgba(255,255,255,0.09);
             border-radius: 16px; padding: 18px; }
.zeta-card .name { font-size: 17px; font-weight: 600; }
.zeta-card .place { font-size: 13px; color: rgba(242,242,245,0.55); }
.zeta-card .kind-icon { color: @accent; }
.zeta-row { padding: 7px 0; }
.zeta-row .title { font-size: 16px; }
.zeta-badge { min-width: 22px; min-height: 22px; border-radius: 11px; background: #2FBF71; color: #FFFFFF; }
.zeta-badge.failed { background: #E5484D; }
.zeta-undo { border: 1px solid @accent; border-radius: 999px; padding: 1px 12px; min-height: 22px;
             background: transparent; color: @accent; font-size: 12px; }
.zeta-undo:hover { background: alpha(@accent, 0.16); }
.zeta-outline { border: 1px solid rgba(255,255,255,0.18); border-radius: 10px; background: transparent;
                color: #F2F2F5; padding: 6px 14px; }
.zeta-outline:hover { background: rgba(255,255,255,0.08); }
.zeta-stage .zeta-name { font-size: 15px; font-weight: 700; letter-spacing: 0.5em; color: @accent; }
.zeta-status { font-size: 18px; color: rgba(242,242,245,0.92); }
.zeta-you { border: 1px solid rgba(255,255,255,0.16); border-radius: 999px; padding: 8px 20px;
            background: rgba(255,255,255,0.035); font-size: 16px; color: rgba(242,242,245,0.86); }
.zeta-answer { font-weight: 500; color: #FFFFFF; }
.zeta-answer.large { font-size: 30px; }
.zeta-answer.medium { font-size: 23px; }
.zeta-answer.small { font-size: 18px; }
.zeta-stage.compact .zeta-answer.large { font-size: 24px; }
.zeta-stage.compact .zeta-answer.medium { font-size: 19px; }
.zeta-stage.compact .zeta-answer.small { font-size: 16px; }
.zeta-stage.compact .zeta-status { font-size: 16px; }
.zeta-ask { background: rgba(22,22,26,0.9); border: 1px solid rgba(255,255,255,0.10);
            border-radius: 16px; padding: 16px 18px; }
.zeta-bar { background: rgba(20,20,24,0.92); border: 1px solid rgba(255,255,255,0.09);
            border-radius: 18px; padding: 10px 14px; }
.zeta-bar entry { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10);
                  border-radius: 12px; padding: 8px 14px; color: #F2F2F5; caret-color: @accent;
                  min-height: 24px; font-size: 15px; }
.zeta-bar entry:focus-within { border-color: @accent; }
.zeta-round { min-width: 40px; min-height: 40px; border-radius: 20px;
              background: rgba(255,255,255,0.07); color: #F2F2F5; }
.zeta-round:hover { background: rgba(255,255,255,0.14); }
.zeta-round.mic-on { background: #E5484D; }
.zeta-send { background: @accent; color: @accent_ink; border-radius: 20px; min-width: 40px; min-height: 40px; }
.zeta-mode-on { background: alpha(@accent, 0.16); border: 1px solid alpha(@accent, 0.55);
                border-radius: 10px; padding: 6px 16px; font-weight: 700; color: #FFFFFF; }
.zeta-hint { font-size: 12px; color: rgba(242,242,245,0.45); }
"""


def answer_markup(text, accent_hex):
    """ZETA's answer as Pango markup: what the model writes in **bold**
    is shown in the accent color, as in the reference picture. The text is
    escaped first: an answer cannot inject markup."""
    t = GLib.markup_escape_text(text or "")
    t = re.sub(r"\*\*(.+?)\*\*", r'<span foreground="%s">\1</span>' % accent_hex, t)
    t = re.sub(r"`([^`\n]+)`", r"<tt>\1</tt>", t)
    t = re.sub(r"(?m)^#{1,6}\s+", "", t)
    return re.sub(r"(?<![*\w])\*(?![\s*])(.+?)(?<![\s*])\*(?![*\w])", r"<i>\1</i>", t)


def draw_wave(ctx, w, h, t, state, color, wave=None):
    """Next to the state: while she reads aloud, a small oscilloscope whose
    trace is her voice (`wave`, from core/particles.py); otherwise five
    small bars, still at rest, moving while she listens or speaks, a slow
    wave while she thinks."""
    if wave is not None and len(wave) > 1:
        n = len(wave)
        mid = h / 2.0
        ctx.save()
        ctx.set_line_join(1)                     # round
        for width, alpha in ((4.0, 0.22), (1.6, 1.0)):   # a soft glow, then the beam
            ctx.move_to(0, mid - float(wave[0]) * mid * 0.9)
            for i in range(1, n, 2):
                ctx.line_to(w * i / (n - 1), mid - float(wave[i]) * mid * 0.9)
            ctx.set_line_width(width)
            ctx.set_source_rgba(color[0], color[1], color[2], alpha)
            ctx.stroke()
        ctx.restore()
        return
    n, gap = 5, 4.0
    bars = min(w, 34.0)                          # the bars keep their size, centered
    left = (w - bars) / 2.0
    bw = max(2.0, (bars - gap * (n - 1)) / n)
    for i in range(n):
        if state == "listening":
            k = 0.35 + 0.65 * abs(math.sin(t * 4.2 + i * 1.3))
        elif state == "replying":
            k = 0.3 + 0.7 * abs(math.sin(t * 7.0 + i * 2.1) * math.sin(t * 2.3 + i))
        elif state == "processing":
            k = 0.3 + 0.35 * (1 + math.sin(t * 3.0 - i * 0.9)) / 2
        else:
            k = (0.25, 0.45, 0.7, 0.45, 0.25)[i]
        bh = max(bw, h * k)
        x, y = left + i * (bw + gap), (h - bh) / 2
        r = bw / 2
        ctx.new_sub_path()
        ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
        ctx.arc(x + bw - r, y + r, r, 1.5 * math.pi, 2 * math.pi)
        ctx.arc(x + bw - r, y + bh - r, r, 0, 0.5 * math.pi)
        ctx.arc(x + r, y + bh - r, r, 0.5 * math.pi, math.pi)
        ctx.close_path()
        ctx.set_source_rgba(color[0], color[1], color[2], 0.95 if state != "idle" else 0.55)
        ctx.fill()


def _version():
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VERSION_ID="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return ""


def _chip():
    box = Gtk.Box(spacing=8, css_classes=["zeta-chip"], valign=Gtk.Align.CENTER)
    dot = Gtk.Box(css_classes=["zeta-dot"], valign=Gtk.Align.CENTER)
    label = Gtk.Label(xalign=0)
    box.append(dot)
    box.append(label)
    return box, dot, label


class ZetaMode(Gtk.Overlay):
    """The view. `host` is the window: this view calls host.submit(text),
    host.on_send_from(entry), host.on_mic(), host.toggle_talk(),
    host.leave_zeta_mode(), host.stop_speaking(), host.undo_action(entry_id),
    host.show_opened(item), and draws with host.snapshot_presence() (the
    face, core/face_view.py) and host.draw_wave(ctx, w, h)."""

    def __init__(self, host):
        super().__init__(css_classes=["zeta-stage"])
        self.host = host
        self._layout = None
        self._answer_text = ""

        # the face, behind everything and as large as the view; it also
        # tells the size of the view for the layout
        self.face = FaceView(host, focus=self._focus, hexpand=True, vexpand=True)
        self.face.connect("resize", self._resized)
        self.set_child(self.face)

        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add_overlay(stage)
        self.set_measure_overlay(stage, True)

        # --- top: brand on the left, chips on the right
        top = Gtk.Box(spacing=12, margin_top=24, margin_start=36, margin_end=36)
        if os.path.exists(LOGO):
            top.append(Gtk.Image(file=LOGO, pixel_size=36, valign=Gtk.Align.CENTER))
        version = _version()
        top.append(Gtk.Label(label=("ZETA RAYS OS " + version).strip(), css_classes=["zeta-brand"],
                             margin_start=6))
        top.append(Gtk.Box(hexpand=True))
        self.net_chip, self.net_dot, self.net_label = _chip()
        top.append(self.net_chip)
        self.mic_chip, mic_dot, mic_label = _chip()
        mic_dot.add_css_class("mic")
        mic_label.set_text(tr("Microphone on"))
        self.mic_chip.set_visible(False)
        top.append(self.mic_chip)
        # guest mode (5.0, intelligence/guest.py): nothing of the owner is used
        self.guest_chip, guest_dot, self.guest_label = _chip()
        guest_dot.add_css_class("guest")
        self.guest_chip.set_visible(False)
        top.append(self.guest_chip)
        stage.append(top)

        # --- the place of the face (drawn by self.face, behind)
        self.area = Gtk.Box(hexpand=True, height_request=260, margin_top=8)
        stage.append(self.area)

        # --- ZETA, the state, the pill, the answer
        stage.append(Gtk.Label(label="ZETA", css_classes=["zeta-name"], margin_top=4))
        state_row = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER, margin_top=6)
        self.wave = Gtk.DrawingArea(content_width=64, content_height=22, valign=Gtk.Align.CENTER)
        self.wave.set_draw_func(lambda _a, ctx, w, h: host.draw_wave(ctx, w, h))
        self.status = Gtk.Label(css_classes=["zeta-status"])
        state_row.append(self.wave)
        state_row.append(self.status)
        stage.append(state_row)

        self.you = Gtk.Label(css_classes=["zeta-you"], halign=Gtk.Align.CENTER, margin_top=16,
                             ellipsize=Pango.EllipsizeMode.END, max_width_chars=70, visible=False)
        stage.append(self.you)

        # a wrapping label asks for the width of one word: inside a centered
        # scrolled window it would wrap at every word. The scrolled window
        # takes the whole width; the label stays centered at its own width.
        self.answer = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                justify=Gtk.Justification.CENTER, xalign=0.5, halign=Gtk.Align.CENTER,
                                max_width_chars=46, css_classes=["zeta-answer", "large"])
        self.answer_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                propagate_natural_height=True,
                                                max_content_height=260, margin_top=14,
                                                hexpand=True, visible=False)
        self.answer_scroll.set_child(self.answer)
        stage.append(self.answer_scroll)

        # a question that needs a click (confirm an action, search the web)
        self.slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER, margin_top=12)
        stage.append(self.slot)
        # zeta-core adds and removes the questions itself: the face makes
        # room while one is open (screen.stage_heights)
        self._slot_kids = self.slot.observe_children()
        self._slot_kids.connect("items-changed", lambda *_: self._fit())
        self._height = 0
        stage.append(Gtk.Box(vexpand=True))

        # --- bottom: the field, the voice, and the way back
        bar = Gtk.Box(spacing=8, css_classes=["zeta-bar"], margin_start=44, margin_end=44,
                      margin_bottom=28, margin_top=12)
        self.entry = Gtk.Entry(hexpand=True, placeholder_text=tr("Write to ZETA…"))
        self.entry.connect("activate", lambda e: host.submit(e.get_text()))
        bar.append(self.entry)
        self.mic = Gtk.Button(css_classes=["zeta-round"], tooltip_text=tr("Speak"))
        self.mic.set_child(Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic"))
        self.mic.connect("clicked", lambda *_: host.on_mic())
        self.talk = Gtk.Button(css_classes=["zeta-round"], tooltip_text=tr(
            "Talk with ZETA: she answers aloud and listens again"))
        self.talk.set_child(Gtk.Image.new_from_icon_name("audio-headset-symbolic"))
        self.talk.connect("clicked", lambda *_: host.toggle_talk())
        self.stop_voice = Gtk.Button(css_classes=["zeta-round"], tooltip_text=tr("Stop the voice"),
                                     visible=False)
        self.stop_voice.set_child(Gtk.Image.new_from_icon_name("media-playback-stop-symbolic"))
        self.stop_voice.connect("clicked", lambda *_: host.stop_speaking())
        self.send = Gtk.Button(css_classes=["zeta-send"], tooltip_text=tr("Send"))
        self.send_icon = Gtk.Image.new_from_icon_name("go-up-symbolic")
        self.send.set_child(self.send_icon)
        self.send.connect("clicked", lambda *_: host.on_send_from(self.entry))
        for b in (self.mic, self.talk, self.stop_voice, self.send):
            bar.append(b)
        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=8, margin_end=8))
        bar.append(Gtk.Label(label=tr("ZETA mode"), css_classes=["zeta-mode-on"], valign=Gtk.Align.CENTER))
        back = Gtk.Button(label=tr("Classic desktop"), css_classes=["zeta-outline"],
                          valign=Gtk.Align.CENTER, tooltip_text=tr("Back to the ZETA window (Esc)"))
        back.connect("clicked", lambda *_: host.leave_zeta_mode())
        bar.append(back)
        stage.append(bar)

        # --- left column: what ZETA opened
        self.left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.START,
                            valign=Gtk.Align.START, margin_start=44, margin_top=140,
                            width_request=screen.COLUMN_WIDTH, visible=False)
        self.left.append(Gtk.Label(label=tr("What ZETA opened").upper(), xalign=0,
                                   css_classes=["zeta-column-head"]))
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, css_classes=["zeta-card"])
        row = Gtk.Box(spacing=14)
        self.opened_icon = Gtk.Image(pixel_size=40, css_classes=["kind-icon"], valign=Gtk.Align.START)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        self.opened_name = Gtk.Label(xalign=0, css_classes=["name"], ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.opened_place = Gtk.Label(xalign=0, css_classes=["place"], ellipsize=Pango.EllipsizeMode.START)
        texts.append(self.opened_name)
        texts.append(self.opened_place)
        row.append(self.opened_icon)
        row.append(texts)
        card.append(row)
        self.opened_button = Gtk.Button(css_classes=["zeta-outline"], halign=Gtk.Align.START)
        self.opened_button.connect("clicked", lambda *_: host.show_opened(self._opened))
        card.append(self.opened_button)
        self.left.append(card)
        self.add_overlay(self.left)
        self._opened = None

        # --- right column: what ZETA is doing
        self.right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.END,
                             valign=Gtk.Align.START, margin_end=44, margin_top=140,
                             width_request=screen.COLUMN_WIDTH, visible=False)
        self.right.append(Gtk.Label(label=tr("What ZETA is doing").upper(), xalign=0,
                                    css_classes=["zeta-column-head"]))
        self.actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["zeta-card"])
        self.right.append(self.actions)
        self.add_overlay(self.right)
        self._rows = []

        self.set_network(None)
        self.set_state("idle")

    # ------------------------------------------------------------ layout
    def _focus(self, w, h):
        """Where her face is in the view: the middle of its place, as high
        as its place: (cx, cy, side)."""
        ok, rect = self.area.compute_bounds(self.face)
        if ok and rect.get_height() > 8:
            return (rect.get_x() + rect.get_width() / 2.0, rect.get_y() + rect.get_height() / 2.0,
                    rect.get_height())
        return (w / 2.0, h * 0.3, h * 0.45)

    def _resized(self, _area, w, h):
        GLib.idle_add(self._apply_layout, w, h)

    def _apply_layout(self, w, h):
        lay = screen.layout(w, h)
        if lay == self._layout:
            return False
        self._layout = lay
        self._height = h
        self._fit()
        if lay.compact:
            self.add_css_class("compact")
        else:
            self.remove_css_class("compact")
        self.answer.set_max_width_chars(40 if lay.columns else 56)
        self.left.set_size_request(lay.column_width, -1)
        self.right.set_size_request(lay.column_width, -1)
        self._sides()
        return False

    def _fit(self):
        """The face, the answer and an open question share the height."""
        if self._layout is None:
            return
        asking = self.slot.get_first_child() is not None
        face, answer, _question = screen.stage_heights(self._height, self._layout, asking)
        self.area.set_size_request(-1, face)
        self.answer_scroll.set_max_content_height(answer)

    def question_height(self):
        """How tall the text of a question under the answer may be before
        it scrolls (its buttons stay below it, always visible)."""
        lay = self._layout or screen.layout(1280, 800)
        return screen.stage_heights(self._height or 800, lay, True)[2]

    def _sides(self):
        columns = self._layout.columns if self._layout else False
        self.left.set_visible(screen.side_visible(columns, self._opened is not None))
        self.right.set_visible(screen.side_visible(columns, bool(self._rows)))

    # ------------------------------------------------------------ content
    def set_state(self, state):
        self.status.set_text(screen.status_text(state))

    def set_you(self, text):
        pill = screen.you_said(text)
        self.you.set_text(pill)
        self.you.set_visible(bool(pill))

    def set_answer(self, text, accent_hex="#3A8DFF"):
        self._answer_text = text or ""
        size = screen.answer_size(self._answer_text)
        for c in ("large", "medium", "small"):
            if c == size:
                self.answer.add_css_class(c)
            else:
                self.answer.remove_css_class(c)
        self.answer.set_markup(answer_markup(self._answer_text, accent_hex))
        self.answer_scroll.set_visible(bool(self._answer_text.strip()))
        adj = self.answer_scroll.get_vadjustment()
        GLib.idle_add(lambda: (adj.set_value(adj.get_upper()), False)[1])

    def set_network(self, site, used=None):
        text, kind = screen.network_chip(site, used)
        self.net_label.set_text(text)
        for w in (self.net_chip, self.net_dot):
            if kind == "online":
                w.add_css_class("online")
            else:
                w.remove_css_class("online")

    def set_guest(self, text):
        self.guest_label.set_text(text or "")
        self.guest_chip.set_visible(bool(text))

    def set_mic(self, on):
        self.mic_chip.set_visible(bool(on))
        if on:
            self.mic.add_css_class("mic-on")
        else:
            self.mic.remove_css_class("mic-on")

    def set_talking(self, on):
        if on:
            self.talk.add_css_class("mic-on")
        else:
            self.talk.remove_css_class("mic-on")

    def set_busy(self, busy):
        self.send_icon.set_from_icon_name("process-stop-symbolic" if busy else "go-up-symbolic")
        self.send.set_tooltip_text(tr("Stop") if busy else tr("Send"))

    def set_opened(self, item):
        self._opened = item
        if item is not None:
            icon = None
            if item.kind == "file":
                try:
                    ctype, _unsure = Gio.content_type_guess(item.target, None)
                    gicon = Gio.content_type_get_symbolic_icon(ctype)
                    names = gicon.get_names() if hasattr(gicon, "get_names") else []
                    icon = names[0] if names else None
                except Exception:  # noqa: BLE001 - a generic icon then
                    icon = None
            self.opened_icon.set_from_icon_name(opened.icon_name(item, icon))
            self.opened_name.set_text(item.name)
            self.opened_place.set_text(item.place)
            self.opened_place.set_visible(bool(item.place))
            self.opened_button.set_label(opened.button_label(item))
        self._sides()

    def set_actions(self, rows):
        """rows: core.screen.Action, newest first."""
        child = self.actions.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.actions.remove(child)
            child = nxt
        self._rows = list(rows or [])
        for a in self._rows:
            line = Gtk.Box(spacing=12, css_classes=["zeta-row"])
            badge = Gtk.Image.new_from_icon_name("object-select-symbolic" if a.ok else "window-close-symbolic")
            badge.add_css_class("zeta-badge")
            if not a.ok:
                badge.add_css_class("failed")
            badge.set_valign(Gtk.Align.CENTER)
            line.append(badge)
            title = Gtk.Label(label=a.title, xalign=0, hexpand=True, css_classes=["title"],
                              ellipsize=Pango.EllipsizeMode.END, tooltip_text=a.title)
            line.append(title)
            if a.can_undo:
                undo = Gtk.Button(label=tr("Undo"), css_classes=["zeta-undo"], valign=Gtk.Align.CENTER,
                                  tooltip_text=a.undo_label or None)
                undo.connect("clicked", self._undo_clicked, a.id)
                line.append(undo)
            self.actions.append(line)
        self._sides()

    def _undo_clicked(self, button, entry_id):
        button.set_sensitive(False)
        self.host.undo_action(entry_id)

    def ask(self, widget):
        """Show a question that needs a click under the answer."""
        self.slot.append(widget)
