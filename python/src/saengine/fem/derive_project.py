"""The analysis model of a project from the texts of its files, for every program that needs it:
reading the parts, their stamps, and the derivation (:mod:`saengine.fem.derive`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def derive_fem(
    bim_text: str,
    objects_text: str,
    materials_text: str,
    settings_text: str,
    model_folder: str | None = None,
    soil_text: str | None = None,
    mep_text: str | None = None,
    substructure_text: str | None = None,
    loads_text: str | None = None,
    architecture_text: str | None = None,
) -> dict[str, Any]:
    """The analysis model (``model.osmodel`` text) of the building model with the settings' loads.

    Returns ``{"text", "notes", "summary"}`` (and ``"pushoverText"``, the pushover model, when
    the settings ask for pushovers; ``"historyText"``, the nonlinear time history model, when
    they ask for it; ``"thermalText"``, the temperature case's fixed-end forces
    for ``08 FEM/thermal.json``, when the settings have the case T; ``"ssiText"``, the soil
    springs for ``08 FEM/ssi.json``, when the column supports are soil springs), or
    ``{"problems"}`` when an input has errors.

    ``mep_text`` (``07 MEP/mep.json``) and ``substructure_text`` (``09 Substructure/
    substructure.json``: for soil springs, and for the earth pressure H on basement walls) are
    read beside ``model_folder`` when not
    given. The MEP file's stamp (of what the model takes from it, ``derive.mep_stamp``) is recorded
    (key ``mep``) once it is more than the placeholder,
    the substructure's (key ``substructure``) when the supports are soil springs.

    ``loads_text`` (``05 Floor Plan/loads.json``, :mod:`saengine.library.line_loads`, read
    beside ``model_folder`` when not given): the line and point loads on members; its stamp is
    recorded (key ``loads``) once it has a load. With end offsets the result also has
    ``"facesText"``, the support face offsets for ``08 FEM/faces.json``
    (:mod:`saengine.structural.end_zones`).

    ``architecture_text`` (``05 Floor Plan/architecture.json``, read beside ``model_folder``
    when not given): its walls and rooms load the model (:mod:`saengine.structural.architecture_loads`);
    its stamp is recorded (key ``architecture``) once it has a wall or a room.

    The site class is resolved here (``saengine.library.settings.resolve_site_class``): with
    the source "From the soil report", the soil report's governing class replaces the entered
    one. ``soil_text`` is the soil report's text; when it is not given, the project's
    ``01 Soil Report/soil-report.json`` beside ``model_folder`` (``08 FEM``) is read. The soil
    report's stamp is recorded with the other sources (key ``soil``) whenever the source is
    "From the soil report", even when the report gives no class yet.
    """

    from pydantic import ValidationError

    from saengine.fem.derive import derive_fem as derive
    from saengine.fem.derive import model_text
    from saengine.library.bim import BuildingModel
    from saengine.library.materials import MaterialLibrary
    from saengine.library.objects import ObjectLibrary
    from saengine.library.settings import ProjectSettings, read_soil_text, resolve_site_class
    from saengine.project.stamps import mep_stamp, objects_stamp
    from saengine.structural.model_basics import settings_stamp, stamp

    inputs = {
        "bim": (BuildingModel, bim_text, "Building model"),
        "objects": (ObjectLibrary, objects_text, "Object types"),
        "materials": (MaterialLibrary, materials_text, "Materials"),
        "settings": (ProjectSettings, settings_text, "Project settings"),
    }
    parsed = {}
    for key, (model, text, label) in inputs.items():
        try:
            parsed[key] = model.model_validate_json(text)
        except ValidationError as exc:
            return {
                "problems": [
                    f"{label}: {e['msg'].removeprefix('Value error, ')}" for e in exc.errors()
                ]
            }
    if not parsed["bim"].elements and not parsed["bim"].additions.members:
        # FD-4: an empty building model (not built yet) is a failure, not "0 nodes, up to date".
        return {
            "problems": [
                (
                    "the building model (6 BIM) has no members yet: open 6 BIM and use Build "
                    "from Floor Plan (or Build from Structural Model) first, then derive again"
                )
            ],
            "emptyBuilding": True,
        }
    stamps = {key: stamp(text) for key, (_, text, _) in inputs.items()}
    # The settings without the project's details and title block (X28): typing a name there
    # leaves the model current.
    stamps["settings"] = settings_stamp(settings_text)
    # Nor the bars (N-X9): a bar-only Apply leaves the analysis current.
    stamps["objects"] = objects_stamp(objects_text)
    if soil_text is None and model_folder:
        soil_text = read_soil_text(Path(model_folder).parent)
    settings, site = resolve_site_class(parsed["settings"], soil_text)
    # The soil report is a source whenever the settings take the site class from it, also while
    # it gives no class yet (placeholder, no boreholes): boreholes added later then make the
    # model out of date.
    if parsed["settings"].site.siteClassSource == "soilReport" and soil_text is not None:
        stamps["soil"] = stamp(soil_text)
    site_notes = [site["note"]] if site["source"] == "soilReport" else []
    from saengine.library import mep as mep_library
    from saengine.library import substructure as substructure_library

    root = Path(model_folder).parent if model_folder else None
    if mep_text is None and root is not None:
        mep_text = _read(root / mep_library.MEP_FILE)
    try:
        mep = mep_library.parse(mep_text)
    except ValueError as exc:
        return {"problems": [f"MEP: {_first_line(exc)}"]}
    if mep_text and _has_content(mep):
        stamps["mep"] = mep_stamp(mep_text)
    from saengine.library import line_loads as ll

    if loads_text is None and root is not None:
        loads_text = _read(root / ll.LOADS_FILE)
    try:
        member_loads = ll.parse(loads_text)
    except ValueError as exc:
        return {"problems": [f"Line loads: {_first_line(exc)}"]}
    if member_loads.loads:
        stamps["loads"] = stamp(loads_text or "")
    from saengine.library import architecture as arch_lib
    from saengine.structural.architecture_loads import has_loads

    if architecture_text is None and root is not None:
        architecture_text = _read(root / arch_lib.ARCHITECTURE_FILE)
    try:
        architecture = arch_lib.parse(architecture_text)
    except ValueError as exc:
        return {"problems": [f"Architecture: {_first_line(exc)}"]}
    if has_loads(architecture):
        stamps["architecture"] = stamp(architecture_text or "")
    # The substructure: the foundations of the soil springs, and the earth pressure options and
    # retaining walls of the basement walls' case H (saengine.substructure.basement_loads).
    from saengine.substructure.basement_loads import has_earth_pressure

    springs = settings.analysis.supports == "soilSprings"
    if substructure_text is None and root is not None:
        substructure_text = _read(root / substructure_library.SUBSTRUCTURE_FILE)
    try:
        substructure = substructure_library.parse(substructure_text)
    except ValueError as exc:
        if springs:
            return {"problems": [f"Substructure: {_first_line(exc)}"]}
        substructure = None
    earth = has_earth_pressure(parsed["bim"], parsed["objects"], substructure)
    if springs or earth:
        stamps["substructure"] = stamp(substructure_text or "")
        if soil_text is not None:
            stamps["soil"] = stamp(soil_text)
    from saengine.codes.registry import recording_tables
    from saengine.fem.derive import MechanismError, sources_description
    from saengine.project.stamps import CODE_TABLES_KEY, code_tables_text

    try:
        with recording_tables() as tables_read:
            derivation = derive(
                parsed["bim"],
                parsed["objects"],
                parsed["materials"],
                settings,
                stamps,
                model_folder,
                mep=mep if _has_content(mep) else None,
                substructure=substructure,
                soil_text=soil_text,
                member_loads=member_loads if member_loads.loads else None,
                architecture=architecture if has_loads(architecture) else False,
            )
    except MechanismError as exc:  # #303: end releases that leave part of the model free
        return {"problems": [f"Building model: {exc}"]}
    # The settings' stamp with the overrides of the code tables the derivation read only, and
    # those tables: a project override the analysis never reads (a ramp slope, φ) leaves the
    # model current (B10-32 of usability walk 3).
    stamps["settings"] = settings_stamp(settings_text, code_tables=tables_read)
    stamps[CODE_TABLES_KEY] = code_tables_text(tables_read)
    meta = derivation.project.get("meta")
    if isinstance(meta, dict):
        meta["description"] = sources_description(stamps)
    if model_folder:
        from saengine.structural.derivation import keep_derivation

        # The derivation's notes and code values for the report (it need not derive again).
        keep_derivation(model_folder, derivation)
    result = {
        "text": model_text(derivation.project),
        "notes": site_notes + list(derivation.notes),
        "summary": derivation.summary,
    }
    if derivation.pushover is not None:
        result["pushoverText"] = model_text(derivation.pushover)
    if derivation.history is not None:  # B36
        result["historyText"] = model_text(derivation.history)
    if derivation.thermal is not None:
        result["thermalText"] = json.dumps(derivation.thermal)
    if derivation.ssi is not None:
        result["ssiText"] = json.dumps(derivation.ssi, indent="\t", ensure_ascii=False) + "\n"
    if derivation.faces is not None:
        result["facesText"] = json.dumps(derivation.faces, ensure_ascii=False)
    # B37: the isolation design for ``08 FEM/isolation.json`` (saengine.structural.isolation).
    if derivation.isolation is not None:
        result["isolationText"] = json.dumps(derivation.isolation, indent=1, ensure_ascii=False)
    # Alpha 9 P6: the damper design for ``08 FEM/dampers.json`` (saengine.fem.dampers).
    if getattr(derivation, "dampers", None) is not None:
        result["dampersText"] = json.dumps(derivation.dampers, indent=1, ensure_ascii=False)
    return result


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _first_line(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__


def _has_content(mep: Any) -> bool:
    """Whether an MEP model has anything the analysis model takes (equipment, openings, shafts,
    an overhead plumbing tank)."""
    from saengine.mep.loads import has_model_content

    return has_model_content(mep)
