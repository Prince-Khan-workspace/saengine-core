# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The programs' JSON-RPC methods, one file for each program.

The server serves the files it finds here: the single app has them all, a program installed on its
own has only its own file and the shared methods (:mod:`saengine.rpc.shared`). A file has

- ``register(server)``: adds the program's methods;
- ``warm()``, optional: imports done in a thread once the server runs;
- ``part_statuses(project_root)``, optional: the status of each part, for a project's archive.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType


def installed() -> list[ModuleType]:
    """The program files that are present, by name."""
    names = sorted(m.name for m in pkgutil.iter_modules(__path__))
    return [importlib.import_module(f"{__name__}.{name}") for name in names]
