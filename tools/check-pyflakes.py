#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pyflakes over the Python code: unused imports and variables, undefined
names, redefinitions.

    tools/check-pyflakes.py [PATH...]

Without arguments it checks the image's Python modules (usr/lib/zeta), the
Python programs among the commands and helpers (usr/local/bin, usr/libexec,
usr/local/libexec: pyflakes picks the files with a python shebang) and
tools/. Needs pyflakes (Debian/Ubuntu: python3-pyflakes).

A line may be exempted with the flake8 marker: "# noqa" exempts it from
every message, "# noqa: F401,E402" only from the codes it names. It is meant
for imports made for their side effect, such as the capability modules that
register themselves when capabilities.py imports them.

Exit code 1 when a message is left.
"""
import os
import re
import sys

from pyflakes import api, messages, reporter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
DEFAULT_PATHS = [os.path.join(CHROOT, d) for d in ("usr/lib/zeta", "usr/local/bin", "usr/libexec",
                                                   "usr/local/libexec")] + [os.path.join(ROOT, "tools")]
# flake8's codes for the pyflakes messages
CODES = {
    messages.UnusedImport: "F401",
    messages.ImportShadowedByLoopVar: "F402",
    messages.ImportStarUsed: "F403",
    messages.LateFutureImport: "F404",
    messages.ImportStarUsage: "F405",
    messages.MultiValueRepeatedKeyLiteral: "F601",
    messages.MultiValueRepeatedKeyVariable: "F602",
    messages.FStringMissingPlaceholders: "F541",
    messages.IsLiteral: "F632",
    messages.RedefinedWhileUnused: "F811",
    messages.UndefinedName: "F821",
    messages.UndefinedExport: "F822",
    messages.UndefinedLocal: "F823",
    messages.UnusedVariable: "F841",
}
NOQA = re.compile(r"#\s*noqa(?::\s*(?P<codes>[A-Z][0-9]+(?:[,\s]+[A-Z][0-9]+)*))?", re.IGNORECASE)


def exempt(message, lines):
    """True when the message's line carries a noqa marker that covers it."""
    if not 0 < message.lineno <= len(lines):
        return False
    m = NOQA.search(lines[message.lineno - 1])
    if not m:
        return False
    if not m.group("codes"):
        return True
    return CODES.get(type(message)) in re.split(r"[,\s]+", m.group("codes").upper())


class Collector(reporter.Reporter):
    """Keeps the messages to filter them; syntax and read errors are printed
    at once and always count."""
    def __init__(self):
        super().__init__(sys.stdout, sys.stderr)
        self.found = []
        self.errors = 0

    def flake(self, message):
        self.found.append(message)

    def syntaxError(self, *args):
        self.errors += 1
        super().syntaxError(*args)

    def unexpectedError(self, *args):
        self.errors += 1
        super().unexpectedError(*args)


def main(paths):
    collector = Collector()
    for path in api.iterSourceCode(paths or DEFAULT_PATHS):
        if "__pycache__" not in path:
            api.checkPath(path, collector)
    left, lines_of = collector.errors, {}
    for message in collector.found:
        name = message.filename
        if name not in lines_of:
            with open(name, encoding="utf-8", errors="replace") as f:
                lines_of[name] = f.read().splitlines()
        if not exempt(message, lines_of[name]):
            print(str(message).replace(ROOT + os.sep, "", 1))
            left += 1
    print("pyflakes: %s (%d message(s))" % ("OK" if not left else "FAILED", left), file=sys.stderr)
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
