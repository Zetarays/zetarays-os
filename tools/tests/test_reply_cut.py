#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A reply stopped at the longest reply allowed ends at its last full
sentence (intelligence/context.end_at_sentence)."""
import json
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                    "live-build", "config", "includes.chroot", "usr", "lib", "zeta")
sys.path.insert(0, ROOT)
from intelligence.context import end_at_sentence  # noqa: E402

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "reply-cut.json")
with open(DATA, encoding="utf-8") as f:
    CASES = [(c["text"], c["want"]) for c in json.load(f)["cases"]]

failed = 0
for text, want in CASES:
    got = end_at_sentence(text)
    if got != want:
        failed += 1
        print("FAIL %r -> %r (want %r)" % (text, got, want))
print("test_reply_cut: %d passed, %d failed" % (len(CASES) - failed, failed))
sys.exit(1 if failed else 0)
