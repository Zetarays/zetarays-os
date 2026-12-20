# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS: Settings › Appearance › Colors (6.0).

A solid color or a two-color gradient as the wallpaper: the palette of
system/wallpapers.py, any color (color picker or HEX), the last colors used,
a gradient builder and "Follow the accent color". The group also makes the
"Solid color" tile that Settings puts after the wallpapers of its gallery:
one click opens the same color picker. Every change is one
zeta-wallpaper command run in a thread; the state shown is read back from
wallpaper.json (system/wallpaper_choice.py), so ZETA and Settings agree.
"""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from i18n import tr  # noqa: E402
from system import desktop_look, wallpapers  # noqa: E402
from system import wallpaper_choice as choice  # noqa: E402
from ui.page_tools import bg, run_quiet, toast  # noqa: E402

GRADIENT_DEFAULT = ("3A8DFF", "7C3AED")

# One style sheet for every swatch color shown (the palette and the recent
# colors), rewritten only when a new color appears.
_CSS = {"provider": None, "colors": set()}


def _paint(colors):
    new = set(colors) - _CSS["colors"]
    if not new:
        return
    _CSS["colors"] |= new
    if _CSS["provider"] is None:
        _CSS["provider"] = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), _CSS["provider"],
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _CSS["provider"].load_from_string("".join(".wallcolor-%s { background: #%s; }\n" % (c, c)
                                              for c in sorted(_CSS["colors"])))


def _rgba(color):
    rgba = Gdk.RGBA()
    rgba.parse("#" + color)
    return rgba


def _hex(rgba):
    return "%02X%02X%02X" % tuple(max(0, min(255, round(v * 255))) for v in (rgba.red, rgba.green, rgba.blue))


class WallpaperColorsGroup(Adw.PreferencesGroup):
    def __init__(self, on_change=None):
        super().__init__(title=tr("Colors"),
                         description=tr("A solid color or a gradient instead of an image: "
                                        "nothing to load, almost no memory."))
        self._on_change = on_change
        self._quiet = False
        self.swatches = []
        _paint(c for c, _n in wallpapers.PALETTE)

        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=6, max_children_per_line=13,
                           column_spacing=10, row_spacing=10, margin_top=8, margin_bottom=8)
        for color, name in wallpapers.PALETTE:
            flow.append(self._swatch(color, name))
        custom = Gtk.Button(icon_name="list-add-symbolic", tooltip_text=tr("Custom color…"),
                            css_classes=["swatch", "swatch-custom"], valign=Gtk.Align.CENTER)
        custom.connect("clicked", self.choose_color)
        flow.append(custom)
        self.add(flow)

        self.hex_row = Adw.EntryRow(title=tr("HEX color, like 8A9A5B"), show_apply_button=True)
        self.hex_row.connect("apply", self._on_hex)
        self.add(self.hex_row)

        self.recent_row = Adw.ActionRow(title=tr("Recent colors"))
        self.recent_box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        self.recent_row.add_suffix(self.recent_box)
        self.add(self.recent_row)

        self.add(self._gradient_row())

        self.follow = Adw.SwitchRow(title=tr("Follow the accent color"),
                                    subtitle=tr("A solid color that changes together with the accent"))
        self.follow.connect("notify::active", self._on_follow)
        self.add(self.follow)
        self.tile = self._gallery_tile()
        self.refresh()

    # ---------------------------------------------------------- widgets
    def _swatch(self, color, name, keep=True):
        b = Gtk.Button(css_classes=["swatch", "wallcolor-" + color], tooltip_text=name,
                       valign=Gtk.Align.CENTER)
        if desktop_look.is_light("#" + color):
            b.add_css_class("swatch-light")       # a light color stays visible on a light theme
        b.color = color
        b.connect("clicked", lambda btn: self._run(["color", btn.color]))
        if keep:
            self.swatches.append(b)
        return b

    def _gallery_tile(self):
        """The tile after the wallpapers of the Settings gallery: it opens the
        color picker, so any solid color is one click away. It shows the solid
        color in use, else a blend of the palette with a + sign."""
        self.tile_color = Gtk.Box(css_classes=["wallpaper-solid"], height_request=72)
        self.tile_icon = Gtk.Image(icon_name="list-add-symbolic", hexpand=True,
                                   halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.tile_color.append(self.tile_icon)
        tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        tile.append(self.tile_color)
        tile.append(Gtk.Label(label=tr("Solid color"), css_classes=["caption"], ellipsize=3))
        button = Gtk.Button(child=tile, css_classes=["wallpaper-thumb"],
                            tooltip_text=tr("Any color you like, from the color picker"))
        button.connect("clicked", self.choose_color)
        return button

    def _gradient_row(self):
        row = Adw.ExpanderRow(title=tr("Gradient"), subtitle=tr("Two colors blending into each other"))
        pair = Adw.ActionRow(title=tr("Colors"))
        self.from_button, self.to_button = (
            Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(title=title, with_alpha=False),
                                  rgba=_rgba(color), valign=Gtk.Align.CENTER)
            for title, color in zip((tr("First color"), tr("Second color")), GRADIENT_DEFAULT))
        pair.add_suffix(self.from_button)
        pair.add_suffix(self.to_button)
        row.add_row(pair)
        self.shape = Adw.ComboRow(title=tr("Shape"), model=Gtk.StringList.new([tr("Linear"), tr("Radial")]))
        self.shape.connect("notify::selected", lambda *_: self.angle.set_sensitive(self.shape.get_selected() == 0))
        row.add_row(self.shape)
        self.angle = Adw.SpinRow.new_with_range(0, 359, 15)
        self.angle.set_title(tr("Angle"))
        self.angle.set_subtitle(tr("Degrees: 0 goes up, 90 to the right"))
        self.angle.set_value(choice.DEFAULT_ANGLE)
        row.add_row(self.angle)
        use = Adw.ActionRow(title=tr("Use this gradient"))
        button = Gtk.Button(label=tr("Apply"), valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        button.connect("clicked", self._on_gradient)
        use.add_suffix(button)
        row.add_row(use)
        return row

    # ---------------------------------------------------------- state
    def refresh(self):
        """Show the saved choice: the selected swatch, the switch, the recent
        colors and the gradient being used."""
        d = choice.read()
        what, value = choice.resolve(d)
        kind = choice.kind(d)
        for b in self.swatches:
            if kind == "color" and b.color == value:
                b.add_css_class("selected")
            else:
                b.remove_css_class("selected")
        self._quiet = True
        self.follow.set_active(kind == "accent")
        if what == "gradient":
            self.from_button.set_rgba(_rgba(value["from"]))
            self.to_button.set_rgba(_rgba(value["to"]))
            self.shape.set_selected(choice.SHAPES.index(value["shape"]))
            self.angle.set_value(value.get("angle", choice.DEFAULT_ANGLE))
        self._quiet = False
        self._show_recent(choice.recent(d))
        self._show_tile(value if kind == "color" else None)

    def _show_recent(self, colors):
        _paint(colors)
        while (child := self.recent_box.get_first_child()) is not None:
            self.recent_box.remove(child)
        for color in colors:
            self.recent_box.append(self._swatch(color, wallpapers.palette_name(color), keep=False))
        self.recent_row.set_visible(bool(colors))

    def _show_tile(self, color):
        """The gallery tile: the solid color in use, selected; else the blend."""
        for css in self.tile_color.get_css_classes():
            if css.startswith("wallcolor-") or css == "wallpaper-solid-any":
                self.tile_color.remove_css_class(css)
        if color:
            _paint([color])
            self.tile_color.add_css_class("wallcolor-" + color)
            self.tile.add_css_class("selected")
        else:
            self.tile_color.add_css_class("wallpaper-solid-any")
            self.tile.remove_css_class("selected")
        self.tile_icon.set_visible(not color)

    # ---------------------------------------------------------- changes
    def _run(self, args):
        def done(ok):
            toast(self, tr("Wallpaper updated") if ok is True else tr("Could not set the wallpaper"))
            (self._on_change or self.refresh)()
        bg(lambda: run_quiet(["zeta-wallpaper"] + args, timeout=90), done)

    def choose_color(self, *_button):
        """The color picker: its palette, and + for any other color."""
        current = choice.resolve(choice.read())
        start = current[1] if current[0] == "color" else "8A9A5B"
        Gtk.ColorDialog(title=tr("Wallpaper color"), with_alpha=False).choose_rgba(
            self.get_root(), _rgba(start), None, self._on_custom_chosen)

    def _on_custom_chosen(self, dialog, result):
        try:
            rgba = dialog.choose_rgba_finish(result)
        except GLib.Error:                  # closed without choosing
            return
        self._run(["color", _hex(rgba)])

    def _on_hex(self, row):
        color = choice.hex6(row.get_text())
        if not color:
            toast(self, tr("That is not a color: use six digits or letters A to F, like 8A9A5B."))
            return
        row.set_text("")
        self._run(["color", color])

    def _on_gradient(self, _button):
        args = ["gradient", _hex(self.from_button.get_rgba()), _hex(self.to_button.get_rgba())]
        if self.shape.get_selected() == 1:
            args.append("radial")
        else:
            args += ["linear", str(int(self.angle.get_value()))]
        self._run(args)

    def _on_follow(self, row, _p):
        if not self._quiet:
            self._run(["follow-accent", "on" if row.get_active() else "off"])
