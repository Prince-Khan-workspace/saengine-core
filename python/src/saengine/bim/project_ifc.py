"""The IFC of a project from the texts of its files, for every program that needs it: reading the
parts and the settings of the export, and writing the file (:mod:`saengine.bim.ifc`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from saengine.fem.derive_project import _first_line, derive_fem


def building_ifc(
    bim_text: str,
    objects_text: str,
    materials_text: str | None,
    name: str,
    substructure_text: str | None = None,
    settings_text: str | None = None,
    mep_text: str | None = None,
    architecture_text: str | None = None,
    rebar_root: str | None = None,
    schema: str | None = None,
    include_structural_analysis: bool | None = None,
    soil_text: str | None = None,
    analytical: Any = None,
    include_connections: bool | None = None,
    include_georeferencing: bool | None = None,
    crs: str | None = None,
    project_root: str | None = None,
) -> dict[str, Any]:
    """The IFC of the building model: ``{"text", "ids", "skipped"}`` or ``{"problems"}``.

    With ``rebar_root`` (the project's folder) the reinforcement cages of its beams and columns
    are in the model too, as IfcReinforcingBar keyed ``rebar:<member>/<n>``
    (``saengine.pipeline.detailing_inputs.rebar_cages``: the detailing of the drawings, from the files
    on disk and the last analysis run's kept design).

    With ``mep_text`` (``07 MEP/mep.json``) its equipment, plinths, sleeves, openings and shafts
    are in the model too; with ``architecture_text`` (``05 Floor Plan/architecture.json``) its
    walls, doors, windows, rooms and finishes, keyed ``arch:<id>`` in ``ids``.

    ``ids`` maps element ids to IFC GlobalIds, for the 3D view to link elements to the project.
    With ``substructure_text`` (``09 Substructure/substructure.json``, once it is no longer the
    placeholder) the foundations are its own, founded from the ground level of ``settings_text``.
    """
    from pydantic import ValidationError

    from saengine.bim.ifc import export_ifc
    from saengine.library.bim import BuildingModel
    from saengine.library.materials import MaterialLibrary
    from saengine.library.objects import ObjectLibrary

    try:
        building = BuildingModel.model_validate_json(bim_text)
        objects = ObjectLibrary.model_validate_json(objects_text)
    except ValidationError as exc:
        return {"problems": [str(e["msg"]) for e in exc.errors()]}
    try:
        materials = MaterialLibrary.model_validate_json(materials_text) if materials_text else None
    except ValidationError:
        materials = None  # material names fall back to their ids
    substructure, ground, problems = _substructure_inputs(
        substructure_text, settings_text, building
    )
    if problems:
        return {"problems": problems}
    from saengine.library.mep import parse as parse_mep

    try:
        mep = parse_mep(mep_text)
    except ValueError as exc:
        return {"problems": [f"MEP: {_first_line(exc)}"]}
    has_mep = bool(
        mep.equipment
        or mep.openings
        or mep.shafts
        or (mep.plumbing is not None and (mep.plumbing.tanks or mep.plumbing.risers))
        or (mep.hvac is not None and (mep.hvac.plant or mep.hvac.ducts))
        or (
            mep.electrical is not None
            and (mep.electrical.equipment or mep.electrical.risers or mep.electrical.trays)
        )
    )
    from saengine.library.architecture import parse as parse_architecture

    try:
        architecture = parse_architecture(architecture_text)
    except ValueError as exc:
        return {"problems": [f"Architecture: {_first_line(exc)}"]}
    rebar = None
    rebar_notes: list[str] = []
    if rebar_root:
        from saengine.pipeline.detailing_inputs import DrawingsError, rebar_cages

        try:
            rebar = rebar_cages(rebar_root, check=False)
        except (DrawingsError, ValueError, OSError) as exc:
            rebar_notes.append(f"Reinforcement: {_first_line(exc)}")
    ifc_cfg: dict[str, Any] = {}
    settings_obj: Any = None
    if settings_text:
        try:
            raw_settings = json.loads(settings_text)
            if isinstance(raw_settings, dict) and isinstance(raw_settings.get("ifc"), dict):
                ifc_cfg = raw_settings["ifc"]
        except ValueError:
            pass
    eff_schema = schema or str(ifc_cfg.get("schema") or "IFC4")
    eff_analysis = (
        include_structural_analysis
        if include_structural_analysis is not None
        else bool(ifc_cfg.get("includeStructuralAnalysis", False))
    )
    eff_geo = (
        include_georeferencing
        if include_georeferencing is not None
        else bool(ifc_cfg.get("includeGeoreferencing", True))
    )
    eff_conn = (
        include_connections
        if include_connections is not None
        else bool(ifc_cfg.get("includeSteelConnections", True))
    )
    eff_crs = crs or str(ifc_cfg.get("crs") or "BTM")
    soil = None
    if soil_text:
        from saengine.library.soil import SoilReport

        try:
            soil = SoilReport.model_validate_json(soil_text)
        except ValidationError:
            soil = None
    if eff_analysis and analytical is None and settings_text:
        from saengine.exporters.analytical import from_osmodel
        from saengine.library.settings import ProjectSettings

        try:
            settings_obj = ProjectSettings.model_validate_json(settings_text)
        except ValidationError:
            settings_obj = None
        root_dir = project_root or rebar_root
        osmodel_data: dict[str, Any] | None = None
        if root_dir:
            osmodel_path = Path(root_dir) / "08 FEM" / "model.osmodel"
            if osmodel_path.is_file():
                try:
                    osmodel_data = json.loads(osmodel_path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    osmodel_data = None
        if osmodel_data is None:
            fem = derive_fem(
                bim_text,
                objects_text,
                materials_text or "{}",
                settings_text,
                str(Path(root_dir) / "08 FEM") if root_dir else None,
                soil_text=soil_text,
                mep_text=mep_text,
                substructure_text=substructure_text,
                architecture_text=architecture_text,
            )
            if fem.get("text"):
                try:
                    osmodel_data = json.loads(fem["text"])
                except ValueError:
                    osmodel_data = None
        if osmodel_data is not None:
            analytical = from_osmodel(
                osmodel_data,
                objects,
                materials or MaterialLibrary(),
                settings_obj,
                name=name,
            )
    try:
        ifc, ids, skipped = export_ifc(
            building,
            objects,
            materials,
            name,
            substructure,
            ground,
            mep if has_mep else None,
            architecture if architecture.instances() else None,
            rebar,
            schema=eff_schema,
            analytical=analytical,
            soil=soil,
            include_connections=eff_conn,
            crs=eff_crs,
            include_georeferencing=eff_geo,
        )
    except ValueError as exc:
        return {"problems": [str(exc)]}
    skipped = [*skipped, *rebar_notes]
    hosts = {w.id: w.base for w in architecture.walls}
    stories = {
        **{f"arch:{w.id}": w.base for w in architecture.walls},
        **{f"arch:{o.id}": hosts[o.wall] for o in [*architecture.doors, *architecture.windows]},
        **{
            f"arch:{key}": r.story
            for r in architecture.rooms
            for key in (r.id, f"{r.id}:flooring", f"{r.id}:ceiling")
        },
        **{f"arch:{c.id}": c.base for c in [*architecture.curtainWalls, *architecture.railings]},
        **{
            f"arch:{i.id}": i.story
            for i in [
                *architecture.roofs,
                *architecture.ramps,
                *architecture.components,
                *architecture.inPlaceElements,
            ]
        },
    }
    return {
        "text": ifc.to_string(),
        "ids": ids,
        "skipped": skipped,
        "architectureStories": {k: v for k, v in stories.items() if k in ids},
    }


def _substructure_inputs(
    substructure_text: str | None, settings_text: str | None, building: Any = None
) -> tuple[Any, float, list[str]]:
    """The substructure that is the source of the foundations (None while it is the placeholder:
    the building model's footings are), the ground level, and problems with either file."""
    from pydantic import ValidationError

    from saengine.library.settings import ProjectSettings
    from saengine.project.foundation_handover import authoritative_substructure

    try:
        substructure = authoritative_substructure(substructure_text, building)
    except ValidationError as exc:
        return None, 0.0, _messages(exc, "Substructure")
    except ValueError as exc:
        return None, 0.0, [f"Substructure: {exc}"]
    ground = 0.0
    if settings_text:
        try:
            ground = ProjectSettings.model_validate_json(settings_text).foundation.groundLevel
        except ValidationError:
            pass  # the settings editor reports it; the ground then stays at 0
    return substructure, ground, []


def _messages(exc: Any, where: str) -> list[str]:
    return [
        f"{where}: {'.'.join(str(p) for p in e['loc'])}: {e['msg'].removeprefix('Value error, ')}"
        for e in exc.errors()
    ]
