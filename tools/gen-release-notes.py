#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write the text of a GitHub release: the newest section of CHANGELOG.md
followed by the downloads table (links, sizes, SHA-256 checksums).

    tools/gen-release-notes.py CHANGELOG.md DELIVERY_DIR OUTPUT.md

DELIVERY_DIR holds the four images and their .sha256 files, as written by
tools/build-all.sh deliver, and, when present, the two lite ISOs
(zetarays-VERSION-ARCH-lite.iso, LITE=1) and the in-place upgrade files
(zetarays-VERSION-upgrade-ARCH.run, tools/make-upgrade.sh). The version comes from the VERSION file; the
newest changelog section must be the one of that version.
"""
import os
import re
import sys

import zeta_version

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://download.zetarays.org/releases"
IMAGES = [("amd64", "iso"), ("amd64", "ova"), ("arm64", "iso"), ("arm64", "ova")]
# the lite ISOs (6.0, no chat model inside): next to the full ISO, when built
LITE = ["amd64", "arm64"]
# upgrade files: same server, folder "upgrade" next to iso/ and ova/
UPGRADES = ["amd64", "arm64"]


def newest_section(text):
    m = re.search(r"^## .*?(?=^## |\Z)", text, re.S | re.M)
    if not m:
        sys.exit("no '## ' section in the changelog")
    return m.group(0).rstrip() + "\n"


def version_of(section):
    m = re.match(r"## (\S+)", section)
    return m.group(1) if m else ""


def manual_lines(delivery, version):
    """Links to the PDF manuals, when the delivery folder has them."""
    # the Italian file name follows the Italian spelling (one more e)
    names = (("Italian", "manual" + "e-it"), ("English", "manual-en"))
    found = [(lang, "zetarays-%s-%s.pdf" % (version, n)) for lang, n in names
             if os.path.exists(os.path.join(delivery, "manual", "zetarays-%s-%s.pdf" % (version, n)))]
    if not found:
        return ""
    return "\nManual (PDF): " + ", ".join(
        "[%s](%s/%s/manual/%s)" % (lang, BASE, version, f) for lang, f in found) + ".\n"


def main(argv):
    if len(argv) != 4:
        sys.exit(__doc__)
    changelog, delivery, output = argv[1:]
    log = open(changelog, encoding="utf-8").read()
    section = newest_section(log)
    # the .run files start from the release tools/make-upgrade.sh was given
    # (ZETA_UPGRADE_FROM, 4.5 by default); the release just before this one
    # gets the update through the apt channel (Settings > Software Update)
    run_from = os.environ.get("ZETA_UPGRADE_FROM", "4.5")
    previous = (re.findall(r"^## (\d+\.\d+(?:\.\d+)?)\b", log, re.M)[1:2] or [""])[0]
    version = zeta_version.require()
    if version_of(section) != version:
        sys.exit("the newest changelog section is %r, VERSION is %s"
                 % (version_of(section), version))
    if "(filled at release)" in section or re.match(r"## .*XX", section):
        sys.exit("the changelog section of %s still has placeholders (date or list)" % version)
    rows = []
    entries = [("zetarays-%s-%s.%s" % (version, arch, kind), arch, kind) for arch, kind in IMAGES]
    entries += [("zetarays-%s-%s-lite.iso" % (version, arch), arch, "iso") for arch in LITE
                if os.path.exists(os.path.join(delivery, "zetarays-%s-%s-lite.iso" % (version, arch)))]
    entries += [("zetarays-%s-upgrade-%s.run" % (version, arch), arch, "upgrade") for arch in UPGRADES
                if os.path.exists(os.path.join(delivery, "zetarays-%s-upgrade-%s.run" % (version, arch)))]
    for name, arch, kind in entries:
        path = os.path.join(delivery, name)
        try:
            digest = open(path + ".sha256").read().split()[0]
        except (OSError, IndexError):
            sys.exit("missing checksum: %s.sha256" % path)
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            sys.exit("not a SHA-256 checksum in %s.sha256" % path)
        size = os.path.getsize(path) / 1e9
        shown = "%.2f GB" % size if size >= 1 else "%.0f MB" % (size * 1000)
        rows.append("| [`%s`](%s/%s/%s/%s/%s) | %s | `%s` |"
                    % (name, BASE, version, arch, kind, name, shown, digest))
    text = (section + "\n### Downloads\n\n| File | Size | SHA-256 |\n|---|---|---|\n"
            + "\n".join(rows) + "\n\nVerify a download with `sha256sum -c FILE.sha256` (Linux), "
            "`shasum -a 256 -c FILE.sha256` (macOS) or `Get-FileHash FILE -Algorithm SHA256` "
            "(Windows PowerShell).\n"
            + ("\nAlready on %s? Open Settings › Software Update: the update arrives there, "
               "without reinstalling.\n" % previous
               if previous and previous != run_from and os.path.isdir(os.path.join(delivery, "apt")) else "")
            + ("\nOn %s? Upgrade in place, without reinstalling: download the `.run` "
               "file of your architecture, then `sudo bash FILE.run --dry-run` and "
               "`sudo bash FILE.run` (docs/UPDATES.md).\n" % run_from
               if any(kind == "upgrade" for _, _, kind in entries) else "")
            + manual_lines(delivery, version))
    with open(output, "w", encoding="utf-8") as f:
        f.write(text)
    print("release notes written: %s (%d lines)" % (output, text.count("\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
