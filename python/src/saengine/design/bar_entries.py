"""Comparing and reporting the reinforcement of an object type."""

from __future__ import annotations

import copy
import json
from typing import Any


def bars_of(reinforcement: dict[str, Any] | None, label: str) -> dict[str, Any] | None:
    """Bars as the proposal reports them: the reinforcement (04 Objects' or 09 Substructure's
    shape) with its description under ``"text"``."""
    if reinforcement is None:
        return None
    return {**copy.deepcopy(reinforcement), "text": label}


def _normal(value: Any) -> Any:
    """``value`` with every number a float and no empty entries, to compare bars."""
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items() if v is not None and k != "text"}
    if isinstance(value, list):
        return [_normal(v) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return value


def _same(a: dict[str, Any], b: dict[str, Any] | None) -> bool:
    """Whether two reinforcements are the same bars (numbers compared as floats; a transverse
    without legs has 2)."""
    if b is None:
        return False
    a, b = _normal(a), _normal(b)
    for bars in (a, b):
        transverse = bars.get("transverse")
        if isinstance(transverse, dict):
            transverse.setdefault("legs", 2.0)
    return a == b


def _dump(data: Any, like: str) -> str:
    """JSON in the indentation of the text it replaces (tabs or spaces); ``like`` itself when
    ``data`` is what it holds (walk 4 W4A-11: a floor plan written in another layout came back
    re-indented with no member moved, so the page read it as edited and said the analysis was
    out of date, while Run All found it current)."""
    try:
        if json.loads(like) == data:
            return like
    except ValueError:
        pass
    indent: str | int = 2
    for line in like.splitlines()[1:3]:
        stripped = line.lstrip(" \t")
        if line != stripped:
            lead = line[: len(line) - len(stripped)]
            indent = "\t" if lead.startswith("\t") else len(lead)
            break
    text = json.dumps(data, indent=indent, ensure_ascii=False)
    return text + ("\n" if like.endswith("\n") else "")


def _change(file: str, item: str, what: str, before: str | None, after: str | None):
    """One change of :func:`apply_proposal`, with its ``message`` for the workbench."""
    if what == "new type":
        message = f"{item}: new type from {before}, {after}"
    elif what == "type":
        message = f"{item}: type {before} → {after} ({file.split('/')[0]})"
    else:
        message = f"{item}: {before or 'no bars'} → {after}"
    return {"file": file, "id": item, "what": what, "from": before, "to": after, "message": message}
