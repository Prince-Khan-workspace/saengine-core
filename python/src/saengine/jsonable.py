# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Answers of the engine as JSON the workbench can parse."""

from __future__ import annotations

import math
from typing import Any


def finite(value: Any) -> Any:
    """``value`` as JSON the workbench can parse: non-finite floats become None (P1 writes
    infinite utilisations where a capacity is zero), numpy scalars Python numbers, tuples
    lists."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): finite(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [finite(v) for v in value]
    item = getattr(value, "item", None)
    if callable(item) and type(value).__module__ == "numpy":
        return finite(item())
    return value
