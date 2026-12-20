#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Modules under usr/lib/zeta that are also run as files.

zeta-health and zeta-diagnostics run `python3 -I /usr/lib/zeta/monitor/unitstate.py`.
With -I, Python adds neither the script's folder nor PYTHONPATH to sys.path, so a
module run this way must insert /usr/lib/zeta itself before it imports i18n or
any other ZETA module. When that line went missing, zeta-health silently stopped
reporting failed services.

  - every `python3 -I /usr/lib/zeta/....py ARGS` found in the image is run the same
    way against the source tree (with /usr/lib/zeta pointed at it): no ImportError
  - every module with a `__main__` block that imports ZETA modules at the top
    inserts /usr/lib/zeta first

    python3 tools/tests/test_script_imports.py
"""
import ast
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
IC = os.path.normpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot"))
ZETA = os.path.join(IC, "usr", "lib", "zeta")
TMP = tempfile.mkdtemp(prefix="zeta-script-imports-")

failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok    " if cond else "FAIL  ") + name + ("" if cond else "  " + repr(detail)))
    if not cond:
        failed += 1


def invocations():
    """(script path under /usr/lib/zeta, argument list) for each `python3 -I` call."""
    found = set()
    pattern = re.compile(r"python3 -I (/usr/lib/zeta/[\w/]+\.py)((?: --?[\w-]+)*)")
    for top in ("usr/local/bin", "usr/local/libexec", "usr/libexec", "usr/lib/zeta", "etc"):
        for root, _dirs, files in os.walk(os.path.join(IC, top)):
            for name in files:
                path = os.path.join(root, name)
                try:
                    with open(path, encoding="utf-8") as f:
                        text = f.read()
                except (UnicodeDecodeError, OSError):
                    continue
                for script, args in pattern.findall(text):
                    found.add((script, tuple(args.split())))
    return sorted(found)


def run_like_the_image(script, args):
    """Run a copy of the script with python3 -I, /usr/lib/zeta pointing at the tree."""
    source = os.path.join(IC, script.lstrip("/"))
    with open(source, encoding="utf-8") as f:
        text = f.read().replace('"/usr/lib/zeta"', repr(ZETA))
    copy = os.path.join(TMP, os.path.basename(script))
    with open(copy, "w", encoding="utf-8") as f:
        f.write(text)
    return subprocess.run([sys.executable, "-I", copy, *args], capture_output=True,
                          text=True, timeout=60, cwd=TMP)


calls = invocations()
check("zeta-health's unitstate.py --health call is found",
      ("/usr/lib/zeta/monitor/unitstate.py", ("--health",)) in calls, calls)
check("zeta-diagnostics' unitstate.py --report call is found",
      ("/usr/lib/zeta/monitor/unitstate.py", ("--report",)) in calls, calls)
for script, args in calls:
    result = run_like_the_image(script, args)
    errors = result.stderr
    check("python3 -I %s %s imports everything" % (script, " ".join(args)),
          "ImportError" not in errors and "ModuleNotFoundError" not in errors, errors[-400:])
    check("python3 -I %s %s exits 0" % (script, " ".join(args)),
          result.returncode == 0, (result.returncode, errors[-400:]))

# Static rule for every module that can be started as a file.
tops = {name[:-3] if name.endswith(".py") else name for name in os.listdir(ZETA)}
for root, _dirs, files in os.walk(ZETA):
    for name in files:
        if not name.endswith(".py"):
            continue
        path = os.path.join(root, name)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if "__name__ == \"__main__\"" not in text:
            continue
        tree = ast.parse(text)
        if any(isinstance(n, ast.ImportFrom) and n.level for n in tree.body):
            continue  # a package module, started with python3 -m
        first_zeta = None
        path_line = None
        for node in tree.body:
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module.split(".")[0]]
            else:
                mods = []
                if path_line is None and "sys.path.insert" in ast.unparse(node):
                    path_line = node.lineno
            if first_zeta is None and any(m in tops for m in mods):
                first_zeta = node.lineno
        rel = os.path.relpath(path, ZETA)
        if first_zeta is None:
            continue
        check("%s inserts /usr/lib/zeta before its first ZETA import" % rel,
              path_line is not None and path_line < first_zeta, (path_line, first_zeta))

print()
if failed:
    print("%d check(s) failed" % failed)
    sys.exit(1)
print("all script import checks passed")
