"""The list of the verification cases (id, title, category, reference problem), for the programs
that show it. The cases themselves are run by :mod:`saengine.verification`, which no program
imports; ``python/tests/test_shared_calculations.py`` keeps the list the same as the cases.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

FILE = Path(__file__).parent / "data" / "verification-cases.json"


@dataclass(frozen=True)
class CaseEntry:
    id: str
    title: str
    category: str
    description: str
    fast: bool


@cache
def cases() -> tuple[CaseEntry, ...]:
    """Every verification case, in the order of the manual."""
    return tuple(CaseEntry(**row) for row in json.loads(FILE.read_text(encoding="utf-8")))
