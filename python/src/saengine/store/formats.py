"""The format versions of the project files, and which of them this program knows.

A file's version is the number its ``schema`` ends in (``saengine.bim/2``); the manifest and a
part not started yet have the number alone, and the analysis model has ``schema_version``. Programs
of the suite are updated separately, so a file may be newer than the program reading it: the store
then refuses that program's saves of it.
"""

from __future__ import annotations

import json
import re

#: The newest format of each file this program reads and writes. ``test_store_formats`` compares
#: these with the models, so a new format cannot be forgotten here.
KNOWN: dict[str, int] = {
    "saengine.project": 1,
    "saengine.soilReport": 1,
    "saengine.projectSettings": 1,
    "saengine.materials": 1,
    "saengine.objects": 1,
    "saengine.floorPlan": 1,
    "saengine.memberLoads": 1,
    "saengine.architecture": 1,
    "saengine.structure": 1,
    "saengine.bim": 2,
    "saengine.mep": 1,
    "saengine.analysisModel": 2,
    "saengine.substructure": 1,
    "saengine.boq": 1,
}

_ID = re.compile(r"(saengine\.[A-Za-z]+)/(\d+)")


def format_of(path: str, data: bytes | None) -> tuple[str, int] | None:
    """The format of the file at ``path`` (relative to the project), as ``(name, version)``; None
    for a file without one."""
    manifest = "/" not in path and path.lower().endswith(".saengine")
    model = path.lower().endswith(".osmodel")
    if data is None or not (manifest or model or path.lower().endswith(".json")):
        return None
    if b'"schema' not in data:
        return None
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict):
        return None
    if model:
        name, version = "saengine.analysisModel", document.get("schema_version")
    elif manifest:
        name, version = "saengine.project", document.get("schema")
    else:
        match = _ID.fullmatch(str(document.get("schema")))
        return (match[1], int(match[2])) if match else None
    return (name, version) if isinstance(version, int) and not isinstance(version, bool) else None


def is_newer(found: tuple[str, int] | None, known: dict[str, int]) -> bool:
    """Whether a file of format ``found`` is newer than a program knowing ``known`` can rewrite."""
    return found is not None and found[1] > known.get(found[0], found[1])
