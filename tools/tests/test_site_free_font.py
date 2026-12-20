#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/site-free-font.py: the public copy of the site has Syne in place of
Clash Display in every page that embeds it (index.html, release-notes.html,
and screenshots/index.html since it took the home page's look on 20 Dec
2026), keeps other pages in subfolders as they are and carries no Clash
Display file."""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "site-free-font.py")

failed = 0


def check(name, cond):
    global failed
    print(("ok   " if cond else "FAIL ") + name)
    failed += 0 if cond else 1


PAGE = """<html><head><style>
  /* --- Clash Display (Indian Type Foundry, ITF Free Font License) --- */
  @font-face{font-family:"Clash Display"; font-weight:600; font-style:normal; font-display:swap;
    src:url(fonts/ClashDisplay-Semibold.woff2) format("woff2")}
  @font-face{font-family:"Clash Display"; font-weight:700; font-style:normal; font-display:swap;
    src:url(fonts/ClashDisplay-Bold.woff2) format("woff2")}
  :root{--display:"Clash Display","Roboto",system-ui,sans-serif}
</style></head><body>%s</body></html>
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


with tempfile.TemporaryDirectory() as tmp:
    site, out = os.path.join(tmp, "site"), os.path.join(tmp, "out")
    write(os.path.join(site, "index.html"), PAGE % "home")
    write(os.path.join(site, "release-notes.html"), PAGE % "notes")
    write(os.path.join(site, "screenshots", "index.html"), PAGE % "shots")
    write(os.path.join(site, "guide", "index.html"), "<html>guide</html>\n")
    write(os.path.join(site, "fonts", "ClashDisplay-Bold.woff2"), "x")
    write(os.path.join(site, "fonts", "LICENSE-ClashDisplay.txt"), "x")
    write(os.path.join(site, "index-original.html"), "x")
    r = subprocess.run([sys.executable, TOOL, site, out], capture_output=True, text=True)
    check("the tool succeeds", r.returncode == 0)

    def read(*parts):
        p = os.path.join(out, *parts)
        return open(p, encoding="utf-8").read() if os.path.exists(p) else ""

    for name, body in (("index.html", "home"), ("release-notes.html", "notes"),
                       ("screenshots/index.html", "shots")):
        page = read(*name.split("/"))
        check(name + ": Syne embedded", 'font-family:"Syne"' in page and "data:font/woff2" in page)
        check(name + ": no Clash Display left", "Clash" not in page)
        check(name + ": text kept", body in page)
    check("guide/index.html copied as it is", read("guide", "index.html") == "<html>guide</html>\n")
    check("Syne license copied", bool(read("fonts", "OFL-Syne.txt")))
    left = [n for _r, _d, files in os.walk(out) for n in files
            if "clash" in n.lower() or n == "index-original.html"]
    check("no Clash Display file and no index-original.html", not left)

    # a site with no release notes page still works
    os.remove(os.path.join(site, "release-notes.html"))
    r = subprocess.run([sys.executable, TOOL, site, out], capture_output=True, text=True)
    check("works without release-notes.html", r.returncode == 0 and not os.path.exists(os.path.join(out, "release-notes.html")))

sys.exit(1 if failed else 0)
