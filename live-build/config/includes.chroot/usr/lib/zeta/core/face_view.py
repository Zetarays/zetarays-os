# SPDX-License-Identifier: GPL-3.0-or-later
"""The view where ZETA's face is shown.

A drawing area whose picture is handed to GTK as one texture (the light of
the particles, core/particles.py Particles.picture()) scaled with a linear
filter: no Cairo surface per frame, no square clip. The texture covers only
the part where there is light; the rest of the view is black.

    view = FaceView(host, focus=lambda w, h: (cx, cy, side))

host.snapshot_presence(view, snapshot, w, h, focus) draws it (zeta-core):
the particles as a texture, or the pyramid (core/presence.py) with Cairo.
`focus` says where her face is in the view (ZETA mode: the place of the
pyramid, the light may go anywhere around it); None: in the middle.

The "resize" signal of Gtk.DrawingArea still tells the size (ZETA mode
uses it for its layout).
"""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402

BLACK = Gdk.RGBA()
BLACK.parse("#000000")


class FaceView(Gtk.DrawingArea):
    def __init__(self, host, focus=None, **kw):
        super().__init__(**kw)
        self._host = host
        self._focus = focus
        self.set_can_target(False)      # the face is shown, never clicked through

    def scale(self):
        """Device pixels per logical pixel (fractional scales too)."""
        native = self.get_native()
        surface = native.get_surface() if native is not None else None
        if surface is not None and hasattr(surface, "get_scale"):
            try:
                return max(1.0, float(surface.get_scale()))
            except (TypeError, GLib.Error):
                pass
        return float(max(1, self.get_scale_factor()))

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        view = Graphene.Rect().init(0, 0, w, h)
        # the picture is computed in blocks of 4 pixels: it may reach a few
        # pixels past the view, never drawn over what is below it
        snapshot.push_clip(view)
        snapshot.append_color(BLACK, view)
        focus = self._focus(w, h) if self._focus is not None else None
        self._host.snapshot_presence(self, snapshot, w, h, focus)
        snapshot.pop()


def append_picture(snapshot, pic):
    """Adds a picture from Particles.picture() to the snapshot: (rgb bytes,
    width, height, (x, y, w, h) in the view)."""
    data, pw, ph, (x, y, rw, rh) = pic
    texture = Gdk.MemoryTexture.new(pw, ph, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(data), pw * 3)
    rect = Graphene.Rect().init(x, y, rw, rh)
    if hasattr(snapshot, "append_scaled_texture"):        # GTK 4.10
        snapshot.append_scaled_texture(texture, Gsk.ScalingFilter.LINEAR, rect)
    else:
        snapshot.append_texture(texture, rect)
