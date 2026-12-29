"""Small helpers of the catalogue: the parameters' base model, merging a patch into a part."""

from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel, ConfigDict

from saengine.actions.errors import refuse
from saengine.actions.result import ActionResult
from saengine.actions.view import ProjectView


class Params(BaseModel):
    """Parameters of an action: unknown names are refused (a misspelt field is not ignored)."""

    model_config = ConfigDict(extra="forbid")


def given(p: BaseModel, *names: str) -> dict[str, Any]:
    """The fields of ``p`` the caller gave (an explicit null included), of ``names`` (or all)."""
    fields = names or tuple(type(p).model_fields)
    return {n: getattr(p, n) for n in fields if n in p.model_fields_set}


def merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """``patch`` merged into a copy of ``base`` (objects merged key by key; a None removes)."""
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def plain(value: Any) -> Any:
    """Pydantic models in ``value`` as JSON data."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True, exclude_none=True)
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def fmt(value: float) -> str:
    return f"{value:g}"


def open_saved(view: ProjectView) -> Any:
    """The project as it is saved, for an action that runs steps on it."""
    from saengine.project.folder import ProjectError, open_project

    try:
        return open_project(view.root)
    except ProjectError as error:
        refuse(f"{error}: create or save the project first.")
        raise


def ran(result: Any, strict: bool) -> ActionResult:
    """The answer of an action that ran steps (:class:`saengine.pipeline.steps.RunAllResult`)."""
    steps = [s.to_json() for s in result.steps]
    bad = [s for s in result.steps if s.status in ("failed", "error")]
    warnings = [f"{s.label}: {s.message}" for s in bad]
    warnings += [f"{s.label}: {s.message}" for s in result.steps if s.status == "warning"]
    data = {
        "summary": result.summary,
        "stoppedAt": result.stopped_at,
        "cancelled": result.cancelled,
        "steps": steps,
        "parts": [p.to_json() for p in result.parts],
    }
    if result.cancelled:
        return ActionResult(ok=False, message=result.summary, warnings=warnings, data=data)
    if bad and strict:
        return ActionResult(
            ok=False,
            message=f"{result.summary} Failed: " + "; ".join(warnings[: len(bad)]),
            warnings=warnings,
            data=data,
        )
    return ActionResult(message=result.summary or "Done.", warnings=warnings, data=data)
