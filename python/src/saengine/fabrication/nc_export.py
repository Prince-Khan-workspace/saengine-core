"""The project's fabrication model and its DSTV NC files (``11 Exports/nc``), for the programs that
make them without the drawings. The other fabrication exports are in :mod:`.export`.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SHOP_FOLDER = "11 Exports/Shop Drawings"
NC_FOLDER = "11 Exports/nc"
SHOP_RECORD = "shop-drawings.json"
SETTINGS_FILE = "02 Project Settings/project-settings.json"
FILES = {
    "settings": SETTINGS_FILE,
    "materials": "03 Materials/materials.json",
    "objects": "04 Objects/objects.json",
    "floorPlan": "05 Floor Plan/floor-plan.json",
    "bim": "06 BIM/bim.json",
}


class FabricationError(RuntimeError):
    """Nothing can be made: why."""


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


@dataclass
class _Project:
    root: Path
    texts: dict[str, str | None]
    settings: Any  # ProjectSettings or None
    fabrication: Any  # library.settings.Fabrication
    drawings: dict[str, Any]  # the drawings settings (dumped)
    title: dict[str, Any]  # the title block's fields (TitleInfo keys)


def _project(project_root: str | Path) -> _Project:
    from saengine.library.settings import Fabrication, ProjectSettings
    from saengine.pipeline.detailing_inputs import drawing_settings

    root = Path(project_root)
    texts = {k: _read(root / v) for k, v in FILES.items()}
    if not texts["bim"] or not texts["objects"]:
        raise FabricationError(
            "The building model (06 BIM) and the object types (04 Objects) are needed."
        )
    settings = None
    if texts["settings"]:
        try:
            settings = ProjectSettings.model_validate_json(texts["settings"])
        except ValueError:
            settings = None
    drawings, title = drawing_settings(texts["settings"])
    try:
        fabrication = Fabrication.model_validate(drawings.get("fabrication") or {})
    except ValueError:
        fabrication = Fabrication()
    info: dict[str, Any] = {}
    if settings is not None:
        project = settings.project.model_dump()
        info = {k: v for k, v in project.items() if isinstance(v, str)}
        if "name" in info:
            info["project"] = info.pop("name")
    info.update({k: v for k, v in title.items() if v is not None})
    return _Project(root, texts, settings, fabrication, drawings, info)


@contextmanager
def _pack(p: _Project) -> Iterator[None]:
    """The project's code pack in force (its overrides) while the exports are made."""
    from saengine.codes import context as code_context

    pack = code_context.pack_for(p.settings, p.root)
    with code_context.project(p.root), code_context.using(pack):
        yield


def _libraries(p: _Project) -> tuple[Any, Any, Any]:
    from saengine.library.bim import BuildingModel
    from saengine.library.materials import MaterialLibrary
    from saengine.library.objects import ObjectLibrary

    bim = BuildingModel.model_validate_json(p.texts["bim"] or "")
    objects = ObjectLibrary.model_validate_json(p.texts["objects"] or "")
    materials = None
    if p.texts["materials"]:
        try:
            materials = MaterialLibrary.model_validate_json(p.texts["materials"])
        except ValueError:
            materials = None
    return bim, objects, materials


def fabrication_model(project_root: str | Path) -> tuple[Any, Any]:
    """``(model, options)``: the project's fabrication model
    (:func:`saengine.fabrication.model.build`) and the options it was made with, under the
    project's code pack."""
    p = _project(project_root)
    with _pack(p):
        return _model(p)


def _model(p: _Project) -> tuple[Any, Any]:
    from saengine.fabrication.model import FabricationOptions, build

    bim, objects, materials = _libraries(p)
    if materials is None:
        raise FabricationError("The materials (03 Materials) are needed to find the steel.")
    opts = FabricationOptions.resolve(p.fabrication)
    model = build(bim, objects, materials, opts)
    if not model.assemblies:
        raise FabricationError(
            "The building model has no structural steel members (object types of 04 Objects "
            "whose material is a steel)."
        )
    return model, opts


def _drawing_of(model: Any) -> dict[str, str]:
    """The drawing named in a part's NC header: its sheet when the shop drawings were made from
    the same marks, else the first assembly it is in."""
    out: dict[str, str] = {}
    for p, _ in model.parts():
        assemblies = model.assemblies_of(p.mark)
        out[p.mark] = assemblies[0] if assemblies else p.mark
    return out


def export_nc(project_root: str | Path) -> dict[str, Any]:
    """One DSTV NC file per part mark into ``11 Exports/nc``."""
    from saengine.fabrication.dstv import NcHeader, write_nc_files

    p = _project(project_root)
    with _pack(p):
        model, _ = _model(p)
    number = p.title.get("number") or ""
    header = NcHeader(
        order=p.fabrication.orderNumber or number or p.title.get("project", ""),
        drawing="",
        phase=p.fabrication.phase,
        marking=p.fabrication.ncMarking,
        comment=f"SAEngine NC-DSTV {p.title.get('project', '')}".strip(),
    )
    folder = p.root / NC_FOLDER
    record = _shop_record(p.root)
    drawings = _drawing_of(model)
    if record is not None:
        # the shop drawings' sheets, when they were made with these marks: a plate's own
        # drawing, else the drawing of the first assembly it is in
        sheets = {r.get("mark"): r.get("sheet") for r in record.get("parts") or []}
        names = {r.get("mark"): r.get("name") for r in record.get("parts") or []}
        of_assembly = {r.get("mark"): r.get("sheet") for r in record.get("assemblies") or []}
        if all(names.get(part.mark) == part.name for part, _ in model.parts()):
            for part, _ in model.parts():
                assemblies = model.assemblies_of(part.mark)
                sheet = sheets.get(part.mark) or (
                    of_assembly.get(assemblies[0]) if assemblies else None
                )
                if sheet:
                    drawings[part.mark] = str(sheet)
    files = write_nc_files(model.parts(), folder, header, drawings)
    notes = list(model.notes)
    for a in model.marked():
        notes += [
            f"{a.mark}: {n}"
            for n in a.notes
            if "slot" in n or "profiled" in n or "web openings" in n
        ]
    notes += _supplied_notes(model)
    return {
        "folder": str(folder),
        "files": [str(f) for f in files],
        "notes": notes,
        "problems": model.problems(),
    }


def _supplied_notes(model: Any) -> list[str]:
    """The assemblies bought made (open-web joists): in the drawings, no NC file."""
    supplied = model.supplied()
    if not supplied:
        return []
    marks = ", ".join(f"{a.mark} ({a.main.name}, {a.quantity} off)" for a in supplied)
    return [f"Open-web steel joists by the joist supplier, no NC files: {marks}."]


def _shop_record(root: Path) -> dict[str, Any] | None:
    text = _read(root / SHOP_FOLDER / SHOP_RECORD)
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
