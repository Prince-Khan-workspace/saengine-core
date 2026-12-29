"""The derivation kept beside an analysis model (its notes and summary)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import saengine

#: The derivation's notes and code values of the analysis model (not stored in the model), kept
#: by whoever derived it (:func:`keep_derivation`), so the report need not derive it again.
DERIVATION_FILE = "08 FEM/model.derivation.json"


def _derivation_key(description: Any) -> str:
    """What a kept derivation must match: the model's recorded sources and the version."""
    return f"{saengine.__version__}|{description}"


def kept_derivation(root: Path, model: dict[str, Any]) -> Any:
    """The derivation kept for the analysis model ``model`` (:func:`keep_derivation`), or None
    when there is none for it (another model, another version)."""
    from types import SimpleNamespace

    try:
        data = json.loads((root / DERIVATION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    description = model.get("meta", {}).get("description")
    if not isinstance(data, dict) or data.get("key") != _derivation_key(description):
        return None
    return SimpleNamespace(notes=data.get("notes") or [], summary=data.get("summary") or {})


def keep_derivation(model_dir: str | Path, derivation: Any) -> None:
    """Keeps the notes and code values of ``derivation`` (:class:`saengine.fem.derive.
    Derivation`) beside the model in ``model_dir`` (``08 FEM``), for the report; a failure is
    ignored (the report then derives the model again)."""
    try:
        description = derivation.project.get("meta", {}).get("description")
        text = json.dumps(
            {
                "key": _derivation_key(description),
                "notes": list(derivation.notes),
                "summary": derivation.summary,
            },
            ensure_ascii=False,
            allow_nan=False,
            default=str,
        )
        (Path(model_dir) / Path(DERIVATION_FILE).name).write_text(text, encoding="utf-8")
    except (OSError, ValueError, TypeError, AttributeError):
        pass
