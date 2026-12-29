"""The IFC file of ``11 Exports`` (the other exports are in :mod:`.exports`)."""

from __future__ import annotations

import re
from pathlib import Path

from saengine.project.folder import Project, write_text

EXPORTS_FOLDER = "11 Exports"
_UNSAFE = re.compile(r'[\\/:*?"<>|]')


class ExportError(RuntimeError):
    """The export could not be written: its problems."""


def _exports(project: Project) -> Path:
    return project.root / EXPORTS_FOLDER


def export_ifc(
    project: Project,
    out: Path | None = None,
    *,
    schema: str | None = None,
    structural_analysis: bool | None = None,
    crs: str | None = None,
) -> list[Path]:
    from saengine.bim.project_ifc import building_ifc

    bim, objects = project.text("bim"), project.text("objects")
    if bim is None or objects is None:
        raise ExportError("The building model and the object types are needed for the IFC.")
    name = project.name or "Project"
    # As the app's ``saengine.bim.ifc`` command: the foundations of 09 Substructure (founded from
    # the settings' ground level) and the coordination elements of 07 MEP are in the IFC too.
    result = building_ifc(
        bim,
        objects,
        project.text("materials"),
        name,
        substructure_text=project.text("substructure"),
        settings_text=project.text("settings"),
        mep_text=project.text("mep"),
        architecture_text=project.text("architecture"),
        schema=schema,
        include_structural_analysis=structural_analysis,
        soil_text=project.text("soil"),
        crs=crs,
        project_root=str(project.root),
    )
    if not result.get("text"):
        raise ExportError(
            "The IFC could not be written: " + "; ".join(result.get("problems") or [])
        )
    target = out or _exports(project) / "IFC" / f"{_UNSAFE.sub('-', name)}.ifc"
    write_text(target, result["text"])
    return [target]
