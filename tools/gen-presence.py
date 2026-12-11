#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes ZETA's body: the glass pyramid cut out of the black pyramid wallpaper.

    python3 tools/gen-presence.py

Reads usr/share/zeta/wallpapers/zeta-pyramid-black.jpg and writes
usr/share/zeta/brand/zeta-presence.png: the pyramid with some floor under it,
fading to transparent at the edges so it sits on any dark background. The
light is not in the picture: core/presence.py draws it at run time.

A developer tool (needs Pillow), run by hand when the wallpaper changes; the
build only copies the PNG. The crop and the triangle below are measured on
the 3840x2160 wallpaper; TRIANGLE in core/presence.py must match (the
fractions printed at the end).
"""
import os
import sys

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARE = os.path.join(ROOT, "live-build/config/includes.chroot/usr/share/zeta")
SRC = os.path.join(SHARE, "wallpapers/zeta-pyramid-black.jpg")
OUT = os.path.join(SHARE, "brand/zeta-presence.png")

CROP = (640, 40, 3200, 2040)                       # left, top, right, bottom
APEX, BASE_L, BASE_R = (1915, 184), (976, 1720), (2864, 1704)
SIZE = (1152, 900)
FADE = 0.12                                        # share of each side that fades out


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def main():
    im = Image.open(SRC).convert("RGB")
    if im.size != (3840, 2160):
        sys.exit("unexpected wallpaper size %s: measure CROP and the triangle again" % (im.size,))
    im = im.crop(CROP).resize(SIZE, Image.LANCZOS)
    w, h = SIZE
    row = [int(255 * smooth(min(x, w - 1 - x) / (w * FADE))) for x in range(w)]
    col = [int(255 * smooth(min(y, h - 1 - y) / (h * FADE))) for y in range(h)]
    alpha = Image.new("L", SIZE)
    alpha.putdata([row[x] * col[y] // 255 for y in range(h) for x in range(w)])
    im.putalpha(alpha)
    im.save(OUT, optimize=True)
    cw, ch = CROP[2] - CROP[0], CROP[3] - CROP[1]
    tri = [((x - CROP[0]) / cw, (y - CROP[1]) / ch) for x, y in (APEX, BASE_L, BASE_R)]
    print("%s: %dx%d, %d KB" % (os.path.relpath(OUT, ROOT), w, h, os.path.getsize(OUT) // 1024))
    print("TRIANGLE = (%s)" % ", ".join("(%.4f, %.4f)" % p for p in tri))


if __name__ == "__main__":
    main()
