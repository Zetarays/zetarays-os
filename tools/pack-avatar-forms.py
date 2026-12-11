#!/usr/bin/env python3
"""Pack the avatar forms exported from the studio (.cache/v50plus/avatar-export/*.f32,
4096 points x 3 float32 each, written by avatar-serve.py) into the file ZETA reads:
usr/share/zeta/avatar/forms.npz, float16, one array per form, named form_<name>."""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", ".cache", "v50plus", "avatar-export")
DST = os.path.join(HERE, "..", "live-build", "config", "includes.chroot",
                   "usr", "share", "zeta", "avatar", "forms.npz")
POINTS = 4096


def main():
    forms = {}
    for name in sorted(os.listdir(SRC)):
        if not name.endswith(".f32"):
            continue
        a = np.fromfile(os.path.join(SRC, name), dtype="<f4")
        if a.size != POINTS * 3 or not np.isfinite(a).all():
            sys.exit("bad form: " + name)
        forms["form_" + name[:-4]] = a.reshape(POINTS, 3).astype(np.float16)
    if "form_logo" not in forms:
        sys.exit("the logo form is missing")
    np.savez_compressed(DST, **forms)
    print(len(forms), "forms,", os.path.getsize(DST) // 1024, "KiB ->", os.path.relpath(DST))


if __name__ == "__main__":
    main()
