"""The text of a project file as SAEngine writes it."""

from __future__ import annotations

import json
from typing import Any


def _clean(value: Any) -> Any:
    """JSON values with whole floats as integers and the rest to 6 decimals."""
    if isinstance(value, float):
        rounded = round(value, 6)
        return int(rounded) if rounded.is_integer() else rounded
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def json_text(model: Any) -> str:
    data = (
        model
        if isinstance(model, dict)
        else model.model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    return json.dumps(_clean(data), indent="\t", ensure_ascii=False) + "\n"
