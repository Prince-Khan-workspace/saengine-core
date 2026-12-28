"""The nonstructural components of a project: the forces of its services, walls and structures."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from saengine.design.nonstructural import (
    MM,
    TABLE,
    architecture_components,
    ground_motion,
    structural_wall_anchorage,
)


def _read(root: Path, relative: str) -> str | None:
    try:
        return (root / relative).read_text(encoding="utf-8")
    except OSError:
        return None


def project_components(root: str | Path, pack: Any = None) -> dict[str, Any]:
    """The components of a project: ``{"covered", "ground" (a, Z, S, sdc, h, driftRatio),
    "equipment", "walls", "structuralWalls", "notes", "clause", "pack"}``. Reads the settings
    (site class resolved as the analysis does), the building model, the architecture, 07 MEP
    (its equipment and its disciplines' tanks and plant) and the materials and objects."""
    from saengine.library.bim import BuildingModel
    from saengine.library.settings import (
        ProjectSettings,
        code_pack,
        read_soil_text,
        resolve_site_class,
    )

    root = Path(root)
    notes: list[str] = []
    text = _read(root, "02 Project Settings/project-settings.json")
    if text is None:
        return {"covered": False, "notes": ["no project settings"]}
    entered = ProjectSettings.model_validate_json(text)
    settings, _ = resolve_site_class(entered, read_soil_text(root))
    pack = pack or code_pack(settings)
    if not pack.has(TABLE):
        return {
            "covered": False,
            "pack": pack.edition or pack.name,
            "notes": ["the code pack has no nonstructural component table"],
        }
    bim_text = _read(root, "06 BIM/bim.json")
    building = BuildingModel.model_validate_json(bim_text) if bim_text else None
    ground = ground_motion(settings, building, pack)
    notes += ground.notes
    elevations = {s.id: float(s.elevation) for s in getattr(building, "stories", []) or []}
    equipment: list[dict[str, Any]] = []
    nonbuilding: list[dict[str, Any]] = []
    walls: list[dict[str, Any]] = []
    structural: list[dict[str, Any]] = []
    materials = objects = None
    try:
        from saengine.library.materials import MaterialLibrary
        from saengine.library.objects import ObjectLibrary

        mtext = _read(root, "03 Materials/materials.json")
        otext = _read(root, "04 Objects/objects.json")
        materials = MaterialLibrary.model_validate_json(mtext) if mtext else None
        objects = ObjectLibrary.model_validate_json(otext) if otext else None
    except ValueError as error:
        notes.append(f"materials or objects not read: {str(error).splitlines()[0]}")
    mep_text = _read(root, "07 MEP/mep.json")
    if mep_text:
        try:
            from saengine.library.mep import parse as parse_mep
            from saengine.mep.loads import seismic_components

            mep = parse_mep(mep_text)
            equipment, more = seismic_components(mep, ground, elevations, materials, pack)
            notes += more
            # Alpha 9 P7: the equipment that is a non-building structure.
            from saengine.design.nonbuilding import structures

            nonbuilding, more = structures(root, mep, settings, ground, elevations, pack)
            notes += more
        except ValueError as error:
            notes.append(f"07 MEP not read: {str(error).splitlines()[0]}")
    arch_text = _read(root, "05 Floor Plan/architecture.json")
    if arch_text:
        try:
            from saengine.library.architecture import parse as parse_arch

            walls, more = architecture_components(parse_arch(arch_text), ground, elevations, pack)
            notes += more
        except ValueError as error:
            notes.append(f"architecture not read: {str(error).splitlines()[0]}")
    if building is not None and objects is not None:
        structural = structural_wall_anchorage(building, objects, materials, ground, pack)
    # Alpha 9 L5: the components' forces from their floor's response spectrum, when the
    # settings ask for it (saengine.structural.floor_spectra; the height formula otherwise).
    from saengine.structural.floor_spectra import apply_to_components

    notes += apply_to_components(root, [*equipment, *walls], ground, pack, settings)
    table = pack.table(TABLE)
    return {
        "covered": True,
        "pack": pack.edition or pack.name,
        "clause": table.source,
        "ground": {
            "a": round(ground.a, 4),
            "Z": ground.Z,
            "S": ground.S,
            "sdc": ground.sdc,
            "h": round(ground.h, 1),
            "driftRatio": ground.drift_ratio,
            "groundFactor": table.force.groundFactor,
        },
        "equipment": equipment,
        "nonBuilding": nonbuilding,
        "walls": walls,
        "structuralWalls": structural,
        "notes": notes,
    }


def _f(value: Any, digits: int = 2) -> str:
    if value is None:
        return "–"
    return f"{float(value):.{digits}f}"


def _force_row(r: Mapping[str, Any]) -> list[str]:
    status = f"exempt ({r['exempt']})" if r.get("exempt") else _f(r["design"])
    return [
        str(r["name"]),
        str(r.get("story", "")),
        str(r["label"]),
        f"{_f(r['alpha'], 2)} / {_f(r['R'], 1)} / {_f(r['Ic'], 1)}",
        _f(r["Wc"]),
        _f(r["zOverH"], 2),
        _f(r["Fc"]),
        status,
        _f(r["Fv"]),
    ]


def report_section(root: str | Path, pack: Any = None) -> dict[str, Any] | None:
    """The calculation report's section on nonstructural components (for
    :mod:`saengine.report.build` to place): ``{"title", "intro", "headers", "rows" (equipment,
    walls, curtain walls), "anchorageHeaders", "anchorage" (structural walls), "notes",
    "clauses"}``; None when the project has no components at all. A pack without the table
    gives a section that says so."""
    found = project_components(root, pack)
    if not found.get("covered"):
        if not found.get("pack"):
            return None
        return {
            "title": "Nonstructural components",
            "intro": f"Not covered by the code pack {found['pack']}.",
            "headers": [],
            "rows": [],
            "anchorageHeaders": [],
            "anchorage": [],
            "notes": found.get("notes", []),
            "clauses": [],
        }
    items = [*found["equipment"], *found["walls"]]
    nonbuilding = found.get("nonBuilding") or []
    if not items and not found["structuralWalls"] and not nonbuilding:
        return None
    g = found["ground"]
    table = (pack or _pack_of(root)).table(TABLE)
    sym = table.force.symbols
    intro = (
        f"{table.force.source}. Site: {sym.get('ground', 'a')} = {g['groundFactor']:g} × Z × S = "
        f"{g['groundFactor']:g} × {g['Z']:g} × {g['S']:g} = {g['a']:.3f} g; Seismic Design "
        f"Category {g['sdc'] or '–'}; roof height h = {g['h'] * MM:.2f} m. {table.force.note}"
    )
    headers = [
        "Component",
        "Story",
        "Row",
        " / ".join(sym.get(k, k) for k in ("amplification", "reduction", "importance")),
        f"{sym.get('weight', 'W')} (kN)",
        "z/h",
        f"{sym.get('force', 'F')} (kN)",
        "Design (kN)",
        "Vertical ± (kN)",
    ]
    rows = [_force_row(r) for r in items]
    anchorage_rows = []
    for r in found["structuralWalls"]:
        a = r["anchorage"]
        anchorage_rows.append(
            [
                str(r["name"]),
                _f(r["perMetre"]),
                _f(a["demand"]),
                _f(a["minimum"]),
                _f(a["design"]),
                "minimum" if a["governs"] == "minimum" else "force",
            ]
        )
    notes = list(found["notes"])
    for r in found["walls"]:
        if r.get("anchorage") is not None:
            notes.append(
                f"{r['name']}: {_f(r['perMetre'])} kN/m out of plane, "
                f"{_f(r['anchorage'])} kN/m to each support ({r['basis']})"
            )
        if r.get("connections"):
            c = r["connections"]
            joint = f", joints {r['joint']:g} mm {r['jointBasis']}" if r.get("joint") else ""
            notes.append(
                f"{r['name']}: connection bodies {_f(c['body'])} kN, fasteners "
                f"{_f(c['fasteners'])} kN{joint}"
            )
    for r in found["structuralWalls"]:  # B34: masonry anchor bolts
        bolts = r.get("anchorBolts")
        if bolts and bolts["checks"]:
            worst = max(bolts["checks"], key=lambda c: c["utilisation"])
            notes.append(
                f"{r['name']}: anchor bolts {'OK' if bolts['ok'] else 'NOT OK'}, governing "
                f"{worst['name']} {worst['demand']:g} / {worst['capacity']:g} {worst['unit']}"
            )
        elif bolts and bolts.get("note"):
            notes.append(f"{r['name']}: anchor bolts {bolts['note']}")
    for r in items:
        if r.get("note"):
            notes.append(f"{r['name']}: {r['note']}")
    notes.append(table.defaults.note)
    clauses = [table.source, *table.sources.values()]
    for part in (table.importance, table.anchorage, table.connections, table.isolation):
        if part is not None and part.source:
            clauses.append(part.source)
    return {
        "title": "Nonstructural components",
        "intro": intro,
        "headers": headers,
        "rows": rows,
        "anchorageHeaders": [
            "Structural wall",
            "Out of plane (kN/m)",
            "At the top (kN/m)",
            "Least (kN/m)",
            "Anchorage (kN/m)",
            "Governs",
        ],
        "anchorage": anchorage_rows,
        # Alpha 9 P7: non-building structures (saengine.design.nonbuilding).
        "nonBuildingHeaders": [
            "Structure",
            "Type",
            "Story",
            "W (kN)",
            "R / Ω0 / Cd",
            "Cs",
            "V (kN)",
            "Governs",
        ],
        "nonBuilding": [
            [
                str(r["name"]),
                str(r["type"]),
                str(r["story"]),
                _f(r["W"]),
                f"{r['R']:g} / {r['omega0']:g} / {r['Cd']:g}",
                _f(r["Cs"], 4),
                _f(r["V"]),
                str(r["governs"]),
            ]
            for r in nonbuilding
        ],
        "nonBuildingNotes": [f"{r['name']}: {r['basis']}" for r in nonbuilding],
        "notes": notes,
        "clauses": clauses,
    }


def _pack_of(root: str | Path) -> Any:
    from saengine.library.settings import ProjectSettings, code_pack

    text = _read(Path(root), "02 Project Settings/project-settings.json")
    settings = ProjectSettings.model_validate_json(text) if text else ProjectSettings()
    return code_pack(settings)


def forces_of(results: Sequence[Mapping[str, Any]]) -> float:
    """Sum of the design forces of ``results`` that are not exempt [kN]."""
    return sum(float(r["design"]) for r in results if not r.get("exempt"))
