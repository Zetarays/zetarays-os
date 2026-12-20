#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""VM-B (19 Dec), Settings › AI on a 4 GB computer with the lite image: the
"ZETA's Brain" group said the brain does not fit, while "Recommended for this
computer" right below offered a Download of the same model (granite4.2:3b, it
needs 8 GB). The recommendation row now stays hidden when the model is not
installed and brain.fits() says it would not fit.

GTK is not needed: gi is replaced by a stand-in, the page's method runs on a
stand-in object.

    python3 tools/tests/test_vmb_fixes.py
"""
import os
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "lib", "zeta"))
sys.path.insert(0, LIB)
sys.modules.setdefault("gi", mock.MagicMock())
sys.modules.setdefault("gi.repository", mock.MagicMock())

from ui import ai_page  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + str(detail) if detail else ""))


REC = {"model": "granite4.2:3b", "why": "good answers", "measured": ""}


def show(installed, fits):
    page = mock.MagicMock()
    with mock.patch.object(ai_page.og, "installed", lambda: True):
        ai_page.AIPage._show_recommendation(page, (installed, dict(REC), fits))
    return page


def visible(widget):
    calls = [c.args[0] for c in widget.set_visible.call_args_list]
    return calls[-1] if calls else None


# 4 GB, lite: not installed, does not fit -> no row, no Download
p = show([], False)
check("4 GB, model missing and too big: the row is hidden", visible(p.recommend_row) is False,
      p.recommend_row.set_visible.call_args_list)
check("4 GB, model missing and too big: no Download offered", visible(p.recommend_get) is not True,
      p.recommend_get.set_visible.call_args_list)

# 8 GB lite: not installed, fits -> the row with Download
p = show([], True)
check("8 GB, model missing: the row is shown", visible(p.recommend_row) is True)
check("8 GB, model missing: Download offered", visible(p.recommend_get) is True)

# installed (whatever the memory): the row without Download
p = show([{"name": "granite4.2:3b"}], False)
check("model installed: the row is shown", visible(p.recommend_row) is True)
check("model installed: no Download", visible(p.recommend_get) is False)

# the background job asks brain.fits about the recommended model itself
asked = []
with mock.patch.object(ai_page.models, "recommendation", lambda: dict(REC)), \
        mock.patch.object(ai_page.og, "models", lambda: []), \
        mock.patch.object(ai_page.brain, "fits", lambda m="": asked.append(m) or False):
    out = ai_page.AIPage._recommendation()
check("the job returns (installed, recommendation, fits)", out == ([], REC, False), out)
check("brain.fits is asked about the recommended model", asked == ["granite4.2:3b"], asked)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
