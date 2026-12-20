# SPDX-License-Identifier: GPL-3.0-or-later
"""Modules loaded at their first use (6.0).

A capability module (agent/cap_*.py) is imported with every other one when
ZETA starts answering, but the module that does its work (the calendar
files, the phone link, restore points, ZETA using the computer...) is needed
only when that capability runs. Binding it with lazy_module() keeps the usual
`A.function()` calls and costs nothing until the first of them: the module is
then imported as usual (importlib's LazyLoader, thread-safe), once, and is the
same object every other import of it gets.
"""
from __future__ import annotations

import importlib.util
import sys


def lazy_module(name: str, package: str | None = None):
    """The module `name` ("..agenda" relative to `package`, or absolute),
    imported at the first attribute read. An already imported module is
    returned as it is."""
    name = importlib.util.resolve_name(name, package)
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.find_spec(name)
    if spec is None:
        raise ModuleNotFoundError("No module named %r" % name, name=name)
    spec.loader = importlib.util.LazyLoader(spec.loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    parent, _, child = name.rpartition(".")
    if parent:
        setattr(sys.modules[parent], child, module)
    return module
