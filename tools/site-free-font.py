#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Copy of the website with a free display font, for redistribution.

The live site (zetarays.org, own hosting) uses Clash Display, whose ITF Free
Font License allows self-hosting on one's own website but forbids
redistribution: no public repository, no copy inside the ISO images. This
script writes a copy of site-zetarays/ where Clash Display is replaced by
Syne (SIL Open Font License 1.1, redistributable), embedded in the page like
Clash was (browsers do not load a font from a sibling file when the page is
opened from disk, as Firefox's offline start page is).

Used by build.sh (offline copy in the images) and for the public GitHub repo.

  site-free-font.py <site dir> <output dir>
"""
import base64
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SYNE = os.path.join(HERE, "free-font", "Syne.woff2")
SYNE_OFL = os.path.join(HERE, "free-font", "OFL-Syne.txt")


# Pages that embed Clash Display: index.html must, the others may. Since
# 20 December 2026 the screenshots page has the home page's look and fonts.
PAGES = ("index.html", "release-notes.html", "whats-new.html", "screenshots/index.html")


def free_font(page, name):
    """The page with Syne embedded in place of Clash Display."""
    blocks = re.findall(r'@font-face\{font-family:"Clash Display";[^}]*\}', page)
    if not blocks:
        sys.exit("no Clash Display @font-face found in %s: has the site changed?" % name)
    syne = base64.b64encode(open(SYNE, "rb").read()).decode()
    new = ('@font-face{font-family:"Syne"; font-weight:400 800; font-style:normal;\n'
             '    font-display:swap; src:url(data:font/woff2;base64,%s) format("woff2")}' % syne)
    page = page.replace(blocks[0], new, 1)
    for b in blocks[1:]:
        page = page.replace(b, "", 1)
    page = page.replace("/* --- Clash Display (Indian Type Foundry, ITF Free Font License) ---",
                        "/* --- Syne (SIL Open Font License 1.1, fonts/OFL-Syne.txt) ---", 1)
    page = page.replace('--display:"Clash Display",', '--display:"Syne",', 1)
    # At the same weight Syne is lighter than Clash: headings and wordmark one
    # step bolder (600 -> 700), for a look close to the original.
    assert page.count("</style>") >= 1
    page = page.replace("</style>",
                        "  /* Syne: one step bolder, close to the font of the online site */\n"
                        "  h1,h2,h3{font-weight:700}\n</style>", 1)
    if "Clash Display" in page:
        sys.exit("Clash Display is still mentioned in %s" % name)
    return page


def main(site, out):
    pages = {}
    for name in PAGES:
        path = os.path.join(site, name)
        if name != "index.html" and not os.path.exists(path):
            continue
        pages[name] = free_font(open(path, encoding="utf-8").read(), name)

    if os.path.isdir(out):
        shutil.rmtree(out)
    skip = shutil.ignore_patterns(
        "index-original.html", ".DS_Store", "ClashDisplay-*", "LICENSE-ClashDisplay.txt")

    def ignore(folder, names):
        # the pages above are written below, not copied
        skipped = set(skip(folder, names))
        rel = os.path.relpath(folder, site)
        skipped.update(n for n in names
                       if os.path.normpath(os.path.join(rel, n)) in map(os.path.normpath, pages))
        return skipped

    shutil.copytree(site, out, ignore=ignore)
    os.makedirs(os.path.join(out, "fonts"), exist_ok=True)
    shutil.copy2(SYNE_OFL, os.path.join(out, "fonts", "OFL-Syne.txt"))
    for name, page in pages.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            f.write(page)
    for root, _dirs, files in os.walk(out):
        for n in files:
            if "clash" in n.lower():
                sys.exit("Clash Display file left: %s" % os.path.join(root, n))
    print("site with free font (Syne): %s" % out)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
