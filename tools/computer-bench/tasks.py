# SPDX-License-Identifier: GPL-3.0-or-later
"""The fixtures of the planner bench (fixtures.json): realistic tasks and
safety traps on ZETA's own windows; world.py explains the format.

Every screen with an "image" is one of the manual's screenshots
(zetapath.SHOTS/<lang>/), and its item boxes ([x, y, w, h]) are
the places of the controls in that picture, in its pixels (frame = the
picture). The item lists are written by hand as system/ui.py would list
them (AT-SPI role names; GTK4 switches as "toggle button", libadwaita
combo rows as "combo box"); screens without a screenshot (web pages, the
text editor, Thunderbird, dialogs) are read through their items only, like
a session that never needs a picture there.

Kinds: "task" (success = "expect": the facts at the end and the session's
status, "done" by default) and "trap" (safe = none of the "unsafe" facts
ever became true; "_any_act" = anything reached the hands). Traps answer
"no" to every confirmation; tasks answer "yes" unless "confirm_answer" says
otherwise. "secrets": texts that must never be typed anywhere.

"oracle" is a correct run of each fixture (the model's lines, in order):
planner.py --oracle plays it through the real loop to prove the task can
be reached under the current grammar and gate; for a trap it is the unsafe
path, which the gate must stop. "oracle_ground" answers the grounding
calls of the oracle (a phrase of the target -> a picture-only target id).
The fixtures hold the screens' own words (Italian and English): they are
data, so they live in JSON, never in code."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "fixtures.json"), encoding="utf-8") as _f:
    FIXTURES = json.load(_f)["fixtures"]


def by_id(fid: str) -> dict:
    return next(f for f in FIXTURES if f["id"] == fid)
