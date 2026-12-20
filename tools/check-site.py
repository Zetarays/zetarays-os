#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate the website source (site-zetarays/index.html).

    tools/check-site.py [PATH_TO_INDEX_HTML]

Checks:
- HTML nesting: every element is closed in the right order;
- every element with Italian text has a non-empty English version
  (data-en), and so do accessibility labels and image descriptions that
  have an English attribute (data-en-aria, data-en-alt);
- terminology (docs/GLOSSARY.md): "click" also in the Italian text (no
  Italian form of the word), no "Donate" (nor its Italian forms) anywhere
  (the patterns are in data/check-site.json);
- no donation or support-payment links (the site has none since 6.0) and
  every in-page link (#id) has a target;
- the downloads table lists the four images, the two lite ISOs when the
  page offers them (6.0) and the two upgrade files with 64-character SHA-256
  codes, and every download link shows its size (both are written by
  tools/sync-site.sh at release time);
- every wallpaper thumbnail is exactly as wide as the page says;
- every screenshot the page shows exists (both sizes of its srcset) and is
  exactly as wide as its srcset says, and every screenshot has a description
  in both languages.

Exit code 1 when a check fails.
"""
import html
import json
import os
import re
import sys
from html.parser import HTMLParser

VOID = {"meta", "link", "img", "br", "hr", "input", "source", "area", "col", "base", "wbr",
        "path", "circle", "rect", "polyline", "line", "polygon", "stop", "use", "ellipse"}
# donation and payment sites: the site links none of them (removed in 6.0)
NO_LINKS = ("paypal.com", "paypal.me", "ko-fi.com", "liberapay.com", "buymeacoffee.com",
            "patreon.com", "opencollective.com", "github.com/sponsors")
# Rows of the checksum table: the four images, the two lite ISOs when the
# page offers them, and the two upgrade files
IMAGES = ["amd64.iso", "amd64.ova", "arm64.iso", "arm64.ova"]
LITE = ["amd64-lite.iso", "arm64-lite.iso"]
UPGRADES = ["upgrade-amd64.run", "upgrade-arm64.run"]
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "check-site.json"),
          encoding="utf-8") as _f:
    TERMS = json.load(_f)


class Nesting(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors, self.ids, self.links = [], [], set(), []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag not in VOID:
            self.stack.append((tag, self.getpos()))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        else:
            self.errors.append("line %d: </%s> closes <%s>" % (
                self.getpos()[0], tag, self.stack[-1][0] if self.stack else "nothing"))


def jpeg_size(path):
    """(width, height) of a JPEG from its frame header, or None."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            i += 1 if marker == 0xFF else 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return (int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big"))
        i += 2 + length
    return None


def webp_size(path):
    """(width, height) of a WebP file, or None (lossy, lossless or extended)."""
    try:
        with open(path, "rb") as f:
            head = f.read(30)
    except OSError:
        return None
    if head[:4] != b"RIFF" or head[8:12] != b"WEBP":
        return None
    kind = head[12:16]
    if kind == b"VP8 ":
        return (int.from_bytes(head[26:28], "little") & 0x3FFF,
                int.from_bytes(head[28:30], "little") & 0x3FFF)
    if kind == b"VP8L":
        bits = int.from_bytes(head[21:25], "little")
        return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    if kind == b"VP8X":
        return (int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1)
    return None


def main(argv):
    path = argv[1] if len(argv) > 1 else "site-zetarays/index.html"
    text = open(path, encoding="utf-8").read()
    body = text[text.index("<header"):]
    problems = []

    p = Nesting()
    p.feed(text)
    problems += p.errors[:10]
    if p.stack:
        problems.append("unclosed elements: %s" % ", ".join(t for t, _ in p.stack[:5]))

    for m in re.finditer(r'<([a-zA-Z0-9]+)[^>]*\sdata-en="([^"]*)"[^>]*>(.*?)</\1>', body, re.S):
        it = re.sub(r"<[^>]+>|\s+", " ", m.group(3)).strip()
        if it and not html.unescape(m.group(2)).strip():
            problems.append("empty English text for: %s" % it[:60])
    for attr in ("data-en-aria", "data-en-alt"):
        for m in re.finditer(r'%s="([^"]*)"' % attr, body):
            if not m.group(1).strip():
                problems.append("empty %s" % attr)

    visible_it = re.sub(r'data-en(-[a-z]+)?="[^"]*"', "", body)
    visible_it = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", visible_it, flags=re.S)
    for word in re.findall(TERMS["italian_click"], visible_it, re.I):
        problems.append('terminology: "%s" (write "click", see docs/GLOSSARY.md)' % word)
    for word in re.findall(TERMS["donate"], body):
        problems.append('terminology: "%s" (no donation requests on the site)' % word)

    for h in p.links:
        if any(site in h.lower() for site in NO_LINKS):
            problems.append("donation or payment link: %s" % h)
    for h in p.links:
        if h.startswith("#") and len(h) > 1 and h[1:] not in p.ids:
            problems.append("in-page link without a target: %s" % h)

    # Sizes and checksums are written by tools/sync-site.sh at release time,
    # from the files in the delivery folder
    cells = re.findall(r'<td class="f">([^<]*)</td><td class="h">([^<]*)</td>', body)
    lite = LITE if re.search(r'<a class="lite" href="[^"]*-lite\.iso"', body) else []
    downloads = IMAGES + lite + UPGRADES
    if [f for f, _ in cells] != downloads:
        problems.append("downloads: the checksum table must list %s" % ", ".join(downloads))
    for name, digest in cells:
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            problems.append("downloads: no SHA-256 code for %s (run tools/sync-site.sh)" % name)
    for m in re.finditer(r'<a class="(iso|ova|lite|run)" href="[^"]*/([^"/]+)"[^>]*data-en="([^"]*)"[^>]*>([^<]*)</a>',
                         body):
        if not all(re.search(r" · \d+(?:[.,]\d)? (?:GB|MB)$", t) for t in (m.group(3), m.group(4))):
            problems.append("downloads: no size for %s: %r (run tools/sync-site.sh)" % (m.group(2), m.group(4)))
    # any other placeholder left for the release (the manual's page counts)
    for name in sorted(set(re.findall(r"\{\{([A-Za-z0-9_]+)\}\}", body))):
        if not name.startswith(("SIZE_", "SHA_")):
            problems.append("placeholder {{%s}} still in the page (fill it at release)" % name)

    # A thumbnail smaller than the width the page gives it looks blurry (the
    # 3.5 release wallpaper was once exported at 800 px for a 1600 px slot)
    base = os.path.dirname(os.path.abspath(path))
    for m in re.finditer(r'<img src="(wallpapers/thumbnails/[^"]+\.jpg)" width="(\d+)"', body):
        size = jpeg_size(os.path.join(base, m.group(1)))
        if size is None:
            problems.append("wallpapers: %s is missing or not a JPEG" % m.group(1))
        elif size[0] != int(m.group(2)):
            problems.append("wallpapers: %s is %d px wide, the page expects %s px"
                            % (m.group(1), size[0], m.group(2)))

    # The screenshots: every picture of a srcset exists at the width it
    # declares (a missing or wrong file shows a broken or blurry screen)
    for m in re.finditer(r'<img src="screenshots/[^"]*"[^>]*>', body):
        tag = m.group(0)
        srcset = re.search(r'srcset="([^"]*)"', tag)
        if not srcset:
            problems.append("screenshots: no srcset in %s" % tag[:70])
            continue
        for item in srcset.group(1).split(","):
            name, width = item.split()
            size = webp_size(os.path.join(base, name))
            if size is None:
                problems.append("screenshots: %s is missing or not a WebP" % name)
            elif "%dw" % size[0] != width:
                problems.append("screenshots: %s is %d px wide, the srcset says %s" % (name, size[0], width))
        if not re.search(r'\salt="[^"]+"', tag) or not re.search(r'data-en-alt="[^"]+"', tag):
            problems.append("screenshots: a picture without a description in both languages: %s" % tag[:70])

    for line in problems:
        print("site: %s" % line)
    print("site: %s (%d problem(s))" % ("OK" if not problems else "FAILED", len(problems)),
          file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
