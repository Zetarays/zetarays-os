#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the pure parts of usr/lib/zeta/system/ocr.py: Tesseract
language packages and the "document photo" ImageMagick options.

    python3 tools/tests/test_ocr.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
from system import ocr  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


check("package", ocr.package_for("ita") == "tesseract-ocr-ita")
check("package variant", ocr.package_for("chi_sim") == "tesseract-ocr-chi-sim")
check("code", ocr.code_for("tesseract-ocr-chi-tra") == "chi_tra")
check("code round trip", all(ocr.code_for(ocr.package_for(c)) == c for c in ("deu_latf", "kor", "eng")))
check("not languages", [ocr.code_for(n) for n in ("tesseract-ocr-all", "tesseract-ocr-osd",
                                                   "tesseract-ocr-script-latn", "tesseract-ocr",
                                                   "tesseract-ocr-", "libtesseract5")]
      == [None] * 6)
names = ["tesseract-ocr-all", "tesseract-ocr-ita", "tesseract-ocr-zzz", "tesseract-ocr-chi-sim",
         "tesseract-ocr-script-grek", "tesseract-ocr-zzz"]
avail = ocr.installable(names)
check("installable", "zzz" in avail and "chi_sim" in avail and "all" not in avail
      and len(avail) == len(set(avail)) and avail == sorted(avail), avail)
args = ocr.photo_args((800, 600))
check("small photo enlarged", args[args.index("-resize") + 1] == "226%", args)
check("enlargement capped", ocr.photo_args((100, 50))[ocr.photo_args((100, 50)).index("-resize") + 1] == "300%")
check("large photo not enlarged", "-resize" not in ocr.photo_args((4000, 3000)))
check("unknown size not enlarged", "-resize" not in ocr.photo_args(None))
check("photo steps", all(a in args for a in ("-colorspace", "Gray", "-deskew", "-normalize", "-auto-orient")))
check("layouts", ocr.LAYOUTS == (3, 4, 6, 11))

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
