"""Which parts of a project the engine of a separate program may write (docs/app-split-plan.md).

The single app writes every part. The engine of one program of the suite writes the main files of
its own parts and the single values of others that its ``program.json`` names under ``mayEdit``;
:data:`PROGRAMS` repeats those two lists, since the file is not installed with the engine (a test
keeps them the same). The workbench asks the same of its own saves
(``platform/saengine/common/program.ts``).
"""

from __future__ import annotations

import functools
import json
import pkgutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from saengine.store import StoreError
from saengine.store.files import is_part_file


@dataclass(frozen=True)
class Program:
    name: str
    parts: tuple[str, ...] = ()
    #: Part id -> the paths in its file it may change without owning the part.
    may_edit: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


PROGRAMS: dict[str, Program] = {
    "soil": Program(
        "SAEngine Soil",
        ("soil",),
        {
            "settings": (
                "site.location",
                "site.zoneCoefficient",
                "site.windSpeed",
                "foundation.allowableBearing",
                "codePack",
            )
        },
    ),
    "codes": Program("SAEngine Codes", ("settings",)),
    "libraries": Program("SAEngine Libraries", ("materials", "objects")),
    "floorplan": Program("SAEngine Floor Plan", ("floorPlan", "structure")),
    "bim": Program("SAEngine 3D BIM", ("bim",)),
    "coordination": Program("SAEngine Coordination", ("mep",)),
    "plumbing": Program("SAEngine Plumbing", (), {"mep": ("plumbing", "storyUses", "openings")}),
    "hvac": Program("SAEngine HVAC", (), {"mep": ("hvac", "storyUses", "openings")}),
    "electrical": Program(
        "SAEngine Electrical", (), {"mep": ("electrical", "storyUses", "openings")}
    ),
    "fire": Program("SAEngine Fire", (), {"mep": ("fire", "storyUses", "openings")}),
    "fem": Program("SAEngine FEM", ("fem",)),
    "substructure": Program("SAEngine Substructure", ("substructure",)),
    "boq": Program("SAEngine BOQ", ("boq",)),
    "drawings": Program("SAEngine Drawings", ("exports",)),
}

#: Folder in the project -> part id.
PART_OF_FOLDER = {
    "01 soil report": "soil",
    "02 project settings": "settings",
    "03 materials": "materials",
    "04 objects": "objects",
    "05 floor plan": "floorPlan",
    "05 structural model": "structure",
    "06 bim": "bim",
    "07 mep": "mep",
    "08 fem": "fem",
    "09 substructure": "substructure",
    "10 boq": "boq",
    "11 exports": "exports",
}


class NotOwned(StoreError):
    """This program may only read ``paths``."""

    code = "not-owned"


@functools.cache
def _installed() -> str | None:
    from saengine.rpc import programs

    names = [m.name for m in pkgutil.iter_modules(programs.__path__)]
    return names[0] if len(names) == 1 and names[0] in PROGRAMS else None


def this_program() -> Program | None:
    """The program this engine is of; None for the single app and the Hub, which write all."""
    found = _installed()
    return PROGRAMS[found] if found else None


def part_of(path: str) -> str | None:
    """The part whose folder ``path`` (relative to the project) is in."""
    folder, _, rest = path.replace("\\", "/").partition("/")
    return PART_OF_FOLDER.get(folder.lower()) if rest else None


def owns(part: str) -> bool:
    program = this_program()
    # The loads and the architecture are files of the floor plan's folder.
    part = "floorPlan" if part in ("loads", "architecture") else part
    return program is None or part in program.parts


def _object(data: bytes | str | None) -> dict[str, Any] | None:
    if data is None:
        return {}
    try:
        text = data.decode("utf-8-sig") if isinstance(data, bytes) else data.removeprefix("\ufeff")
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _differs(a: dict, b: dict, allowed: list[list[str]], at: list[str]) -> bool:
    """Whether the objects differ apart from what is at the ``allowed`` paths."""
    for key in a.keys() | b.keys():
        here = [*at, key]
        below = [p for p in allowed if p[: len(here)] == here]
        if any(len(p) == len(here) for p in below):
            continue
        x, y = a.get(key), b.get(key)
        # The object around an allowed value may come and go with it.
        if below and isinstance(x, dict | None) and isinstance(y, dict | None):
            if _differs(x or {}, y or {}, allowed, here):
                return True
        elif x != y or (key in a) != (key in b):
            return True
    return False


def _refused(program: Program, root: Path, path: str, text: bytes | str | None) -> bool:
    part = part_of(path)
    if part is None or not is_part_file(path) or part in program.parts:
        return False
    file = root / path
    before = file.read_bytes() if file.is_file() else None
    after = text.encode("utf-8") if isinstance(text, str) else text
    if before == after:
        return False
    allowed = [value.split(".") for value in program.may_edit.get(part, ())]
    old, new = _object(before), _object(after)
    if not allowed or after is None or old is None or new is None:
        return True
    if old.keys() <= {"schema"}:  # a part not started yet: empty values are no change
        new = {k: v for k, v in new.items() if k != "schema" and v not in ({}, [])}
        old = {}
    return _differs(old, new, allowed, [])


def _message(program: Program, paths: list[str]) -> str:
    owner = next((p.name for p in PROGRAMS.values() if part_of(paths[0]) in p.parts), "SAEngine")
    folders = ", ".join(dict.fromkeys(p.split("/")[0] for p in paths))
    return (
        f"{program.name} only reads {folders}: open the project in {owner} to change it. "
        f"Nothing was changed there."
    )


def check(root: str | Path, texts: Mapping[str, bytes | str | None]) -> None:
    """NotOwned when this program may not write one of ``texts`` (path in the project -> new
    content, None deletes)."""
    program = this_program()
    if program is None:
        return
    if refused := [p for p, text in texts.items() if _refused(program, Path(root), p, text)]:
        raise NotOwned(_message(program, refused), refused)


def require(part: str, path: str) -> None:
    """NotOwned unless this program owns ``part``, before anything beside its file ``path`` is
    written."""
    if not owns(part):
        raise NotOwned(_message(this_program(), [path]), [path])
