#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write site-zetarays/zeta-forms.js: ZETA's forms for the face on the home page.

    tools/site-zeta-forms.py [FORMS_NPZ] [OUT_JS]

The site's particle face (index.html) takes the same forms as the system's
(/usr/share/zeta/avatar/forms.npz, made in the avatar studio): her symbol
and the forms she takes while resting (core/particles.py IDLE_FORMS), minus
those that read as noise at the size of the site's face. Each form keeps its
first N points (the studio's points are in random order, so the first N are
an even sample) and the same particle goes from form to form, as in the
system. Coordinates become signed bytes (x 100), base64 in a small script:
a script, not JSON, so the offline copy of the site (Firefox's start page,
opened from a file) can load it too.
"""
import base64
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORMS = os.path.join(ROOT, "live-build/config/includes.chroot/usr/share/zeta/avatar/forms.npz")
OUT = os.path.join(ROOT, "site-zetarays/zeta-forms.js")
N = 1700
# her symbol first, then the resting forms in the system's order (IDLE_FORMS),
# without ascii, circuit, sky, binary and net (noise at 100-380 px)
NAMES = ("logo", "crystal", "bits", "atom", "folder", "galaxy", "terminal", "cube", "shield",
         "dna", "saturn", "icosa", "solar", "file", "octa", "radar", "padlock", "cpu",
         "fingerprint")
# forms that turn around (core/particles.py SPINNING)
SPINNING = {"galaxy", "cube", "dna", "saturn", "icosa", "solar", "octa", "cpu", "crystal"}


def main(argv):
    src = argv[1] if len(argv) > 1 else FORMS
    out = argv[2] if len(argv) > 2 else OUT
    with np.load(src, allow_pickle=False) as z:
        parts = []
        for name in NAMES:
            a = z["form_" + name][:N].astype(np.float32)
            if len(a) < N:
                sys.exit("%s: form %s has only %d points" % (src, name, len(a)))
            q = np.clip(np.round(a * 100), -127, 127).astype(np.int8)
            parts.append(q.tobytes())
    data = base64.b64encode(b"".join(parts)).decode("ascii")
    text = ("// ZETA's forms for the face on the home page, from the system's\n"
            "// /usr/share/zeta/avatar/forms.npz (tools/site-zeta-forms.py writes this file)\n"
            "window.ZETA_FORMS = {n: %d, names: %s, spin: %s,\n  data: \"%s\"};\n"
            % (N, "[" + ", ".join('"%s"' % n for n in NAMES) + "]",
               "[" + ", ".join('"%s"' % n for n in NAMES if n in SPINNING) + "]", data))
    with open(out, "w", encoding="ascii") as f:
        f.write(text)
    print("%s: %d forms x %d points, %d bytes" % (out, len(NAMES), N, len(text)))


if __name__ == "__main__":
    main(sys.argv)
