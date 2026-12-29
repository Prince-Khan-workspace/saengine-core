"""The catalogue: importing this package registers every action (see docs/actions.md).

Each module here registers its own; the engine of a separate program has only some of them (its
steps of Run All in :mod:`.run_fem`, say, and not :mod:`.run`).
"""

from __future__ import annotations

import importlib
import pkgutil

from saengine.actions import journal  # noqa: F401 - edit.undo, edit.redo, edit.history

_present = {m.name for m in pkgutil.iter_modules(__path__)}
if "run" in _present:
    _present.discard("run_fem")  # the whole Run All has these steps
for _name in sorted(_present):
    importlib.import_module(f"{__name__}.{_name}")
