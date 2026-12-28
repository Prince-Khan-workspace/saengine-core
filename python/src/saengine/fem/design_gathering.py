"""The design checks of a run gathered once, foundations included, and the required bars from them."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from saengine.design.required import (
    Gathered,
    Options,
    _row,
    beam_demand,
    beam_rows,
    column_requirements,
    column_rows,
    detailing_rows,
    foundation_demands,
    foundation_rows,
    slab_rows,
    stair_rows,
    with_assumed_bars,
)
from saengine.library.bim import BuildingModel
from saengine.library.materials import MaterialLibrary
from saengine.library.settings import ProjectSettings


def gather(out_dir: str | Path, project_path: str | Path, substructure: bool = True) -> Gathered:
    """Runs the design checks (and the substructure's) once, collecting their demands."""
    from saengine.design.check import design

    project_path = Path(project_path)
    root = project_path.resolve().parent.parent

    def read(relative: str) -> str:
        try:
            return (root / relative).read_text(encoding="utf-8")
        except OSError as error:
            raise ValueError(f"{relative} could not be read: {error}") from error

    settings = ProjectSettings.model_validate_json(
        read("02 Project Settings/project-settings.json")
    )
    materials = MaterialLibrary.model_validate_json(read("03 Materials/materials.json"))
    objects_text = read("04 Objects/objects.json")
    objects, assumed = with_assumed_bars(objects_text, materials)
    building = BuildingModel.model_validate_json(read("06 BIM/bim.json"))
    project = json.loads(project_path.read_text(encoding="utf-8"))
    collect: dict[str, Any] = {}
    from saengine.design.check import ensure_seismic_design

    ensure_seismic_design(out_dir, project_path, settings)
    report = design(
        project, out_dir, building, objects, materials, settings, collect=collect, assumed=assumed
    )
    plain = collect.pop("plain", None) if assumed else report
    gathered = Gathered(
        root, report, collect, objects_text, objects, assumed, materials, building, settings
    )
    gathered.plain = plain
    if substructure and (root / "09 Substructure" / "substructure.json").exists():
        from saengine.substructure.context import load_context
        from saengine.substructure.report import report as substructure_report

        try:
            gathered.context = load_context(root, out_dir)
            gathered.substructure = substructure_report(gathered.context)
        except ValueError as error:
            gathered.notes.append(f"9 Substructure not designed: {error}")
    return gathered


def design_required(
    out_dir: str | Path,
    project_path: str | Path,
    options: dict[str, Any] | None = None,
    gathered: Gathered | None = None,
) -> dict[str, Any]:
    """:func:`_design_required` under the project's code pack, as Design Reinforcement
    (alpha 9 C5b, the rule of C8's ``proposal._in_project_pack``: another pack than the default
    one; a pack in force is kept; the default pack's projects as before)."""
    from saengine.codes import context as code_context

    gathered = gathered or gather(out_dir, project_path)
    pack_id = getattr(gathered.settings, "codePack", None)
    if code_context.in_force() is not None or not pack_id or pack_id == code_context.DEFAULT_PACK:
        return _design_required(out_dir, project_path, options, gathered)
    with code_context.using(code_context.pack_for(gathered.settings, gathered.root)):
        return _design_required(out_dir, project_path, options, gathered)


def _design_required(
    out_dir: str | Path,
    project_path: str | Path,
    options: dict[str, Any] | None = None,
    gathered: Gathered | None = None,
) -> dict[str, Any]:
    """The reinforcement required by every element :func:`saengine.design.design_report`
    designs, and by the foundations of 9 Substructure: ``{"code", "elements": [rows],
    "summary", "notes", "combinations"}`` (rows: see the module notes). ``summary``: ``{"rows",
    "elements", "short"`` (rows whose bars provided are less than required), ``"tooSmall"``
    (element ids whose section no bars can make work), ``"assumed"`` (types without bars,
    checked with assumed ones)``}``."""
    opts = Options.of(options)
    gathered = gathered or gather(out_dir, project_path)
    combinations = gathered.collect.get("combinations", [])
    rows: list[dict[str, Any]] = []
    for member in gathered.collect.get("members", []):
        if member["kind"] == "beam":
            demand = beam_demand(member, combinations)
            rows += beam_rows(member, demand, member["type"] in gathered.assumed)
    for type_id, (search, members) in column_requirements(gathered, opts).items():
        for member in gathered.collect.get("members", []):
            if member["type"] == type_id and member["id"] in members:
                index, points = members[member["id"]]
                rows += column_rows(member, search, index, points, type_id in gathered.assumed)
    for member in gathered.collect.get("members", []):
        rows += detailing_rows(member, member["type"] in gathered.assumed)
    for collected in gathered.collect.get("slabs", []):
        rows += slab_rows(collected, combinations, collected["type"] in gathered.assumed)
    # Integrator glue: wall piers (saengine.design.wall_design) and stairs (stairs.py).
    from saengine.design import wall_design

    for collected in gathered.collect.get("walls", []):
        rows += wall_design.required_rows(collected, collected["type"] in gathered.assumed, _row)
    for group in gathered.collect.get("stairs", []):
        rows += stair_rows(group)
    for demand in foundation_demands(gathered):
        rows += foundation_rows(demand)
    notes = list(gathered.notes)
    if gathered.assumed:
        notes.append(
            "No bars entered on "
            + ", ".join(sorted(gathered.assumed))
            + ": checked with assumed bars for the effective depth only."
        )
    notes.append(
        "Beams: zones start (0 - 0.25 L), middle and end (0.75 - 1 L) of each member; the bars "
        "of an object type are the same along the whole member (no curtailment)."
    )
    short = [r for r in rows if r["ok"] is False]
    return {
        "code": gathered.report.get("code"),
        "elements": rows,
        "summary": {
            "rows": len(rows),
            "elements": len({r["element"] for r in rows}),
            "short": len(short),
            "tooSmall": sorted({r["element"] for r in rows if r["tooSmall"]}),
            "assumed": sorted(gathered.assumed),
        },
        "notes": notes,
        "combinations": combinations,
    }
