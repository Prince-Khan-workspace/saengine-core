# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Keeps the project's part files valid when a feature writes them.

A part's file holds what its model defines, no more: a field the model does not know makes the
whole file unreadable for every other part. What a tool keeps beside it (a stock status, the
team, a client's e-mail) goes to the part's register, ``register.json`` in the same folder, and
:func:`read` shows both together. :class:`Guard` is the net under every feature: a part file
that was valid before a feature ran is valid after it, or is put back."""

from __future__ import annotations

import copy
import json
from importlib import import_module
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

REGISTER = "register.json"

_MODELS = {
    "soil": ("soil", "SoilReport"),
    "settings": ("settings", "ProjectSettings"),
    "materials": ("materials", "MaterialLibrary"),
    "objects": ("objects", "ObjectLibrary"),
    "floorPlan": ("floorplan", "FloorPlan"),
    "bim": ("bim", "BuildingModel"),
    "mep": ("mep", "MepModel"),
    "substructure": ("substructure", "Substructure"),
}


def model_of(part: str) -> type[BaseModel] | None:
    """The part's model; None for the BOQ, which has none."""
    if part not in _MODELS:
        return None
    module, name = _MODELS[part]
    return getattr(import_module(f"saengine.library.{module}"), name)


def _problem(error: ValidationError) -> str:
    first = error.errors()[0]
    return f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}"


def split(part: str, data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The data the part's model knows, and the rest by the same names (the items of a list by
    their ids). ValueError when what is left is still not valid."""
    model = model_of(part)
    known, rest = copy.deepcopy(data), {}
    if model is None:
        return known, rest
    try:
        model.model_validate(known)
        return known, rest
    except ValidationError as error:
        unknown = [e["loc"] for e in error.errors() if e["type"] == "extra_forbidden"]
    for where in unknown:
        holder, kept, path = known, rest, []
        for step in where[:-1]:
            # The place names the kind of an item too ("objects.0.column.owner"): not a key.
            if isinstance(holder, list) and isinstance(step, int) and step < len(holder):
                holder = holder[step]
                path.append(str(holder.get("id", step)) if isinstance(holder, dict) else str(step))
            elif isinstance(holder, dict) and step in holder:
                holder = holder[step]
                path.append(str(step))
        if isinstance(holder, dict) and where[-1] in holder:
            for name in path:
                kept = kept.setdefault(name, {})
            kept[str(where[-1])] = holder.pop(where[-1])
    try:
        model.model_validate(known)
    except ValidationError as error:
        raise ValueError(_problem(error)) from error
    return known, rest


def _merge(data: Any, rest: Any) -> Any:
    if isinstance(data, list) and isinstance(rest, dict):
        for item in data:
            if isinstance(item, dict) and str(item.get("id")) in rest:
                _merge(item, rest[str(item["id"])])
        return data
    if isinstance(data, dict) and isinstance(rest, dict):
        for key, value in rest.items():
            data[key] = _merge(data[key], value) if key in data else value
    return data


def _register(root: Path, relative: str) -> Path:
    return (root / relative).parent / REGISTER


def read(root: Path, relative: str) -> dict[str, Any] | None:
    """The part's file with its register's fields; None when the file is missing or not JSON."""
    found = []
    for path in (root / relative, _register(root, relative)):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        found.append(data if isinstance(data, dict) else None)
    return None if found[0] is None else _merge(found[0], found[1] or {})


def save(root: Path, relative: str, part: str, data: dict[str, Any]) -> None:
    """Writes the part's own fields to its file and the others to its register. ValueError,
    with nothing written, when a value does not fit the part."""
    known, rest = split(part, data)
    for path, content in ((root / relative, known), (_register(root, relative), rest)):
        if content or path.is_file():
            text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
            path.write_text(text, encoding="utf-8")


def _is_valid(part: str, content: bytes) -> bool:
    try:
        data = json.loads(content.decode("utf-8"))
        model = model_of(part)
        if model is not None:
            model.model_validate(data)
    except ValueError:
        return False
    return True


class Guard:
    """The part files as they were; :meth:`restore` puts back those a feature spoiled."""

    def __init__(self, root: Path | None, files: dict[str, str]) -> None:
        self._before: dict[str, tuple[Path, bytes]] = {}
        for part, relative in files.items() if root is not None else ():
            path = root / relative
            if path.is_file():
                self._before[part] = (path, path.read_bytes())

    def restore(self) -> list[str]:
        """The parts put back."""
        spoiled = []
        for part, (path, before) in self._before.items():
            now = path.read_bytes() if path.is_file() else None
            if now == before or (now is not None and _is_valid(part, now)):
                continue
            if _is_valid(part, before):
                path.write_bytes(before)
                spoiled.append(part)
        return spoiled
