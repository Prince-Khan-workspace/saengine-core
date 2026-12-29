"""What the drawings, the bill, the IFC and the fabrication files detail the bars with: the drawing
settings, the kept design checks and the bar marks of the last drawing set, and the 3D cages made
from them. Generating the drawings themselves is :mod:`saengine.pipeline.drawings`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_ID = "saengine.drawings/1"
FOLDER = "11 Exports/Drawings"
RECORD = "drawings.json"
FEM_MODEL = "08 FEM/model.osmodel"


class DrawingsError(RuntimeError):
    """The drawings could not be generated: the problems."""


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _record(folder: Path) -> dict[str, Any] | None:
    text = _read(folder / RECORD)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("schema") == SCHEMA_ID else None


def drawing_settings(settings_text: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(settings, title)``: the ``drawings`` section of Project Settings (its defaults when
    there is none) and the title block fields it gives (:class:`TitleInfo` keys)."""
    from saengine.library.settings import Drawings, ProjectSettings
    from saengine.units import project_units, units_json

    drawings = Drawings()
    project: dict[str, Any] = {}
    units_text = ""
    if settings_text:
        try:
            settings = ProjectSettings.model_validate_json(settings_text)
        except ValueError:
            # The sheets still draw; the title block then takes what is valid of the drawings
            # section, else the defaults. Project Settings shows the problem itself.
            try:
                raw = json.loads(settings_text)
            except ValueError:
                raw = {}
            raw = raw if isinstance(raw, dict) else {}
            try:
                drawings = Drawings.model_validate(raw.get("drawings") or {})
            except ValueError:
                drawings = Drawings()
            project = raw.get("project") if isinstance(raw.get("project"), dict) else {}
        else:
            drawings = settings.drawings
            project = settings.project.model_dump()
            # C13: the sheets' display units (dimensions in feet and inches, bar names).
            units_text = units_json(project_units(settings))
    revisions = [
        {"rev": r.code, "date": r.date or "", "description": r.description or "", "by": r.by or ""}
        for r in drawings.revisions
    ]
    title: dict[str, Any] = {
        "firm": drawings.firm,
        "engineer": drawings.engineer or project.get("engineer"),
        "drawn": drawings.drawnBy,
        "checked": drawings.checkedBy,
        "approved": drawings.approvedBy,
        "number": drawings.projectNumber or project.get("number"),
        "status": drawings.status,
        "revision": revisions[-1]["rev"] if revisions else "0",
        "revisions": revisions,
        "office": drawings.standard.officeLine,
        "disclaimer": drawings.standard.disclaimer,
        "units": units_text,
    }
    return drawings.model_dump(), {k: v for k, v in title.items() if v not in (None, "")}


def kept_detailing_inputs(project_root: str | Path) -> dict[str, Any]:
    """What a generation would detail the bars with, read cheaply (nothing designed again):
    ``{design_report, required, previous}``: the kept design checks and required steel of the
    last analysis run while current, and the bar marks of the last drawing set. The bill's
    "reinforcement from the BBS" (:mod:`saengine.boq.schedule`) uses it so that its marks and
    bars are those of the sheets."""
    root = Path(project_root)
    from saengine.pipeline import design_mode

    model = root / FEM_MODEL
    out = model.parent / f"{model.stem}.results"
    report = required = None
    if (out / "manifest.json").exists():
        try:
            stamp = design_mode.inputs_stamp(out, model)
            report = design_mode.kept(out, stamp, design_mode.REPORT_FILE)
            required = design_mode.kept(out, stamp)
        except Exception:  # noqa: BLE001 - optional inputs
            report = required = None
    previous = (_record(root / FOLDER) or {}).get("marks")
    return {"design_report": report, "required": required, "previous": previous}


def _libraries(root: Path) -> tuple[Any, Any]:
    """The object types and materials of the project (materials None when unreadable)."""
    from saengine.library.materials import MaterialLibrary
    from saengine.library.objects import ObjectLibrary

    objects = ObjectLibrary.model_validate_json(_read(root / "04 Objects/objects.json") or "{}")
    try:
        materials = MaterialLibrary.model_validate_json(
            _read(root / "03 Materials/materials.json") or ""
        )
    except ValueError:
        materials = None
    return objects, materials


def rebar_cages(project_root: str | Path, check: bool = True) -> dict[str, Any]:
    """The 3D reinforcement cages of the project's beams and columns with their congestion
    checks (:func:`saengine.drawings.cages.cage_model`), from the detailing the drawings use:
    the kept design checks and required steel of the last analysis run and the bar marks of the
    last drawing set (nothing is designed again). Raises :class:`DrawingsError` when the
    project cannot be detailed."""
    from saengine.design.detailing import detailing_model
    from saengine.drawings.cages import cage_model

    root = Path(project_root)
    if not (root / "06 BIM/bim.json").exists() or not (root / "04 Objects/objects.json").exists():
        raise DrawingsError("The building model (06 BIM) and the object types are needed.")
    settings, _ = drawing_settings(_read(root / "02 Project Settings/project-settings.json"))
    inputs = kept_detailing_inputs(root)
    try:
        model = detailing_model(
            root,
            design_report=inputs["design_report"],
            required=inputs["required"],
            options={"method": settings["developmentLength"], "curtail": settings["curtail"]},
            previous=inputs["previous"],
        )
    except ValueError as error:
        raise DrawingsError(f"The reinforcement could not be detailed: {error}") from error
    objects, materials = _libraries(root)
    return cage_model(model, objects, materials, check=check)
