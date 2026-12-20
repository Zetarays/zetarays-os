# SPDX-License-Identifier: GPL-3.0-or-later
"""The release version, read from the VERSION file at the top of the
repository: the only place where it is written (docs/BUILD.md, "Version").
Shared by the release tools (check-version, gen-readme, gen-release-notes).
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read():
    """(version, None), or (None, the reason) when VERSION is missing,
    unreadable or not a version number such as 6.0 or 6.0.1."""
    try:
        with open(os.path.join(ROOT, "VERSION"), encoding="ascii") as f:
            text = f.read().strip()
    except (OSError, UnicodeDecodeError):
        return None, "VERSION is missing or unreadable"
    if not re.fullmatch(r"\d+\.\d+(\.\d+)?", text):
        return None, "VERSION does not hold a version number: %r" % text
    return text, None


def require():
    """The version; the program stops with the reason when there is none."""
    version, err = read()
    if err:
        sys.exit(err)
    return version
