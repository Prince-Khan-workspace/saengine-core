# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""What several programs' JSON-RPC methods need, but not every engine: functions two or more of
:mod:`saengine.rpc.programs` call, and the methods several of them serve. A method here is in a
``register_...`` function; each program that has it calls that, and in the single app the first one
counts (the methods every engine has are in :mod:`saengine.rpc.shared`).

- ``cad/convertDwg`` ``{path, cache?}`` -> ``{ok, dxf, warnings, cached}``: a DWG drawing
  converted to DXF by GNU LibreDWG's dwg2dxf (``saengine.library.dwg``; a separate program, in a
  worker thread), or ``{ok: false, code, message}`` (``no-converter``, ``failed``)
- ``cad/convertPdf`` ``{path, page?, cache?, pagesOnly?}`` -> ``{ok, dxf, page, pages, vector,
  size, segments, warnings, cached, scale}`` (``pagesOnly``: ``{ok, pages}``): one page of an architect's PDF as DXF, with its lines for object
  snaps (``saengine.library.pdf_underlay``; in a worker thread), or ``{ok: false, code, message}``
- ``cad/convertPointCloud`` ``{path, cut, thickness, voxel?, tolerance?, trace?}`` -> ``{ok,
  dxf, points, total, segments, bounds, warnings, cached}``: a plan slice of a LAS / XYZ / PTS
  scan as DXF with its traced lines for object snaps (alpha 9 L2, ``saengine.library.
  point_cloud``; in a worker thread), or ``{ok: false, code, message}`` (``needs-library``,
  ``failed``)
- ``cad/pointCloudView`` ``{path, voxel?, limit?}`` -> ``{ok, positions, colors, count, total,
  bounds}``: the scan decimated for the 3D view
- ``cad/snapPointCloud`` ``{path, cut, thickness, voxel?, x, y, radius}`` -> ``{ok, point}``
- ``cad/cleanDxf`` ``{paths}`` -> ``{ok, files: [{path, fixed, errors}]}``: DXF files the app
  wrote repaired in place by ezdxf's auditor (``saengine.library.dxf_audit``)
- ``components/list`` ``{}`` -> the setup's optional components the backend runs (EnergyPlus,
  LibreDWG): ``{energyplus, libredwg}``, each ``{state, path?}`` (``installed``, ``elsewhere``,
  ``missing``; ``installer_components``)
- ``library/steelSections`` ``{}`` -> the standard steel section table
"""

from __future__ import annotations

import dataclasses
import functools
import json
import math
from pathlib import Path
from typing import Any

from saengine.jsonable import finite
from saengine.rpc.shared import _first_line, _read_text


def validate_project(path: str) -> dict[str, Any]:
    """Load ``path`` with the opensees-studio schema and check its references."""
    from opensees_studio.services.persistence import load_project

    notices: list[str] = []
    try:
        project = load_project(path, on_notice=notices.append)
        project.validate_references()
    except Exception as exc:  # noqa: BLE001 - every failure is reported to the user
        return {"ok": False, "errors": [str(exc)], "notices": notices}
    return {
        "ok": True,
        "errors": [],
        "notices": notices,
        "summary": {
            "name": project.meta.name,
            "units": project.meta.units.value,
            "ndm": project.ndm,
            "ndf": project.ndf,
            "nodes": len(project.nodes),
            "elements": len(project.elements),
            "analyses": [
                {"id": case.id, "name": case.name, "type": type(case).__name__}
                for case in project.analyses
            ],
        },
    }


def _messages(exc: Any, where: str) -> list[str]:
    return [
        f"{where}: {'.'.join(str(p) for p in e['loc'])}: {e['msg'].removeprefix('Value error, ')}"
        for e in exc.errors()
    ]


def convert_dwg(path: str, cache: str | None = None) -> dict[str, Any]:
    """A DWG drawing as DXF (``saengine.library.dwg``): ``{"ok", "dxf", "warnings", "cached"}``,
    or ``{"ok": False, "code", "message"}`` (``code`` ``"no-converter"`` or ``"failed"``)."""
    from saengine.library.dwg import ConverterMissing, DwgError, convert

    try:
        return {"ok": True, **convert(path, cache).to_json()}
    except ConverterMissing as exc:
        return {"ok": False, "code": "no-converter", "message": str(exc)}
    except DwgError as exc:
        return {"ok": False, "code": "failed", "message": str(exc)}


def convert_pdf(
    path: str, page: int | None = None, cache: str | None = None, pages_only: bool = False
) -> dict[str, Any]:
    """One page of an architect's PDF as DXF (``saengine.library.pdf_underlay``): ``{"ok",
    "dxf", "page", "pages", "vector", "size", "segments", "warnings", "cached", "scale"}``, or
    ``{"ok": False, "code": "failed", "message"}``; with ``pages_only`` only ``{"ok", "pages"}``
    (read without converting a page: the page picker asks it first)."""
    from saengine.library.pdf_underlay import PdfError, convert, page_count

    try:
        if pages_only:
            return {"ok": True, "pages": page_count(path)}
        return {"ok": True, **convert(path, int(page or 1), cache).to_json()}
    except PdfError as exc:
        return {"ok": False, "code": "failed", "message": str(exc)}


def _number(value: Any, default: float | None = None) -> float | None:
    ok = isinstance(value, int | float) and not isinstance(value, bool)
    return float(value) if ok and math.isfinite(float(value)) else default


def _cloud_error(exc: Exception) -> dict[str, Any]:
    text = str(exc)
    code = "needs-library" if "does not bundle" in text else "failed"
    return {"ok": False, "code": code, "message": text}


def convert_point_cloud(args: dict[str, Any]) -> dict[str, Any]:
    """Alpha 9 L2: a plan slice of a scan as DXF with its traced lines
    (``saengine.library.point_cloud.convert``)."""
    from saengine.library.point_cloud import PointCloudError, convert

    try:
        cut = _number(args.get("cut"), 0.0)
        thickness = _number(args.get("thickness"), 0.0)
        result = convert(
            str(args.get("path") or ""),
            cut,
            thickness,
            _number(args.get("voxel"), 0.0),
            _number(args.get("tolerance")),
            args.get("trace") is not False,
            args.get("cache"),
        )
        return {"ok": True, **result.to_json()}
    except (PointCloudError, OSError) as exc:
        return _cloud_error(exc)


def point_cloud_view(args: dict[str, Any]) -> dict[str, Any]:
    """Alpha 9 L2: the scan decimated for the 3D view (``point_cloud.view_points``)."""
    from saengine.library.point_cloud import MAX_VIEW_POINTS, PointCloudError, view_points

    try:
        limit = int(_number(args.get("limit"), MAX_VIEW_POINTS) or MAX_VIEW_POINTS)
        found = view_points(str(args.get("path") or ""), _number(args.get("voxel"), 0.0), limit)
        return {"ok": True, **found}
    except (PointCloudError, OSError) as exc:
        return _cloud_error(exc)


def snap_point_cloud(args: dict[str, Any]) -> dict[str, Any]:
    """Alpha 9 L2: the nearest point of a plan slice to a picked point (``point_cloud.snap``)."""
    import numpy as np

    from saengine.library.point_cloud import (
        MAX_SLICE_POINTS,
        PointCloudError,
        decimate,
        read_cloud,
        slice_plan,
        snap,
    )

    try:
        cloud = read_cloud(str(args.get("path") or ""))
        plan = slice_plan(
            cloud.points, _number(args.get("cut"), 0.0), _number(args.get("thickness"), 0.0)
        )
        kept = decimate(
            np.column_stack([plan, np.zeros(len(plan))]),
            _number(args.get("voxel"), 0.0),
            MAX_SLICE_POINTS,
        )
        point = snap(
            plan[kept],
            _number(args.get("x"), 0.0),
            _number(args.get("y"), 0.0),
            _number(args.get("radius"), 0.0),
        )
        return {"ok": True, "point": point}
    except (PointCloudError, OSError) as exc:
        return _cloud_error(exc)


def installer_components() -> dict[str, Any]:
    """The setup's optional components the backend runs, found as the backend finds them for
    use (``find_energyplus``, ``find_converter``): ``{"energyplus", "libredwg"}``, each
    ``{"state": "installed" | "elsewhere" | "missing", "path"?}``. ``installed``: the component's
    copy in the app folder; ``elsewhere``: another copy (the environment variable, an installed
    program), which works too. LibreCAD is found by the workbench (``findCadProgram``)."""
    from saengine.hvac.energyplus import bundled_dir as energyplus_dir
    from saengine.hvac.energyplus import find_energyplus
    from saengine.library.dwg import bundled_dir as libredwg_dir
    from saengine.library.dwg import find_converter

    def state(exe: Path | None, bundled: Path) -> dict[str, Any]:
        if exe is None:
            return {"state": "missing"}
        inside = exe.resolve().is_relative_to(bundled.resolve())
        return {"state": "installed" if inside else "elsewhere", "path": str(exe)}

    return {
        "energyplus": state(find_energyplus(), energyplus_dir()),
        "libredwg": state(find_converter(), libredwg_dir()),
    }


def design_report(out_dir: str, project_path: str) -> dict[str, Any]:
    """The RC member design checks of a run (see ``saengine.design.check``): the ones kept for
    the run's inputs (``saengine.pipeline.design_mode.report``: Run All, Apply, the design view
    and the proposal share one run of the checks per change of the project)."""
    from saengine.pipeline.design_mode import report

    return report(out_dir, project_path) or {}


def _mep_call(call: Any) -> dict[str, Any]:
    try:
        return call()
    except ValueError as error:
        return {"problems": [_first_line(error)]}


def mep_systems(project_root: str, mep_text: str | None = None) -> dict[str, Any]:
    """Connector-based MEP systems, totals, critical paths and connectivity checks
    (``saengine.mep.systems.mep_systems_report``), or ``{"problems"}``."""
    from saengine.mep.systems import mep_systems_report

    try:
        return mep_systems_report(project_root, mep_text)
    except (OSError, RuntimeError, ValueError) as error:
        return {"problems": [_first_line(error)]}


def steel_sections() -> dict[str, Any]:
    """SAEngine's standard steel section table (``saengine.library.steel_sections``)."""
    from saengine.library.steel_sections import table_json

    return table_json()


def _load_mep_and_context(project_root: str | Path, mep_text: str | None = None) -> dict[str, Any]:
    from saengine.library import architecture as arch_lib
    from saengine.library.bim import BuildingModel
    from saengine.library.mep import MEP_FILE, parse
    from saengine.library.objects import ObjectLibrary
    from saengine.services.building import Building
    from saengine.services.rooms import read_room_inputs

    root = Path(project_root)
    problems: list[str] = []
    text = mep_text if mep_text is not None else _read_text(root / MEP_FILE)
    try:
        mep = parse(text)
    except ValueError as error:
        raise ValueError(f"{MEP_FILE} is not valid: {error}") from error

    bim = objects = arch = None
    bim_text = _read_text(root / "06 BIM/bim.json")
    if bim_text:
        try:
            bim = BuildingModel.model_validate_json(bim_text)
        except ValueError as error:
            problems.append(f"06 BIM/bim.json is not valid: {error}")
    obj_text = _read_text(root / "04 Objects/objects.json")
    if obj_text:
        try:
            objects = ObjectLibrary.model_validate_json(obj_text)
        except ValueError as error:
            problems.append(f"04 Objects/objects.json is not valid: {error}")
    arch_text = _read_text(root / arch_lib.ARCHITECTURE_FILE)
    if arch_text:
        try:
            arch = arch_lib.parse(arch_text)
        except ValueError as error:
            problems.append(f"05 Floor Plan/architecture.json is not valid: {error}")

    ground = None
    building_use = None
    settings_text = _read_text(root / "02 Project Settings/project-settings.json")
    if settings_text:
        try:
            raw_settings = json.loads(settings_text)
            if isinstance(raw_settings, dict):
                ground = (raw_settings.get("foundation") or {}).get("groundLevel")
                building_use = (raw_settings.get("occupancy") or {}).get("use")
        except ValueError:
            pass
    if not isinstance(ground, int | float):
        ground = None

    rooms, room_problem = read_room_inputs(root, mep.plumbing)
    if room_problem:
        problems.append(room_problem)

    building = Building.of(bim, ground)
    return {
        "root": root,
        "mep": mep,
        "bim": bim,
        "objects": objects,
        "arch": arch,
        "building": building,
        "ground": ground,
        "building_use": building_use,
        "rooms": rooms,
        "problems": problems,
    }


def project_validate_all(project_root: str) -> dict[str, Any]:
    """Validate every part of the project using :func:`saengine.pipeline.validate.validate_project`."""
    from saengine.pipeline.validate import validate_project
    from saengine.project.folder import open_project

    try:
        proj = open_project(project_root)
        parts = validate_project(proj)
        part_rows = [p.to_json() for p in parts]
        flat_problems = [
            {
                "part": p.part,
                "file": p.file,
                "severity": prob.get("severity", "error"),
                "path": prob.get("path", ""),
                "message": prob.get("message", ""),
            }
            for p in parts
            for prob in p.problems
        ]
        errors = sum(p.errors for p in parts)
        warnings = sum(len(p.problems) - p.errors for p in parts)
        return finite(
            {
                "ok": errors == 0,
                "parts": part_rows,
                "problems": flat_problems,
                "summary": {
                    "parts": len(parts),
                    "ok": sum(1 for p in parts if p.state == "ok"),
                    "errors": errors,
                    "warnings": warnings,
                },
            }
        )
    except Exception as error:  # noqa: BLE001
        return {
            "ok": False,
            "parts": [],
            "problems": [{"part": "project", "severity": "error", "message": _first_line(error)}],
            "summary": {},
        }


def _panel_json(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, str)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _panel_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_panel_json(v) for v in value]
    if hasattr(value, "model_dump") and callable(value.model_dump):
        # Pydantic models (settings, drafting standards): their JSON form.
        return _panel_json(value.model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _panel_json(dataclasses.asdict(value))
    if hasattr(value, "item") and callable(value.item):
        try:
            return _panel_json(value.item())
        except Exception:  # noqa: BLE001
            return str(value)
    if hasattr(value, "__geo_interface__"):
        return _panel_json(value.__geo_interface__)
    return value if isinstance(value, (int, float, str, bool)) else str(value)


def _load_settings(root: Path, notes: list[str]) -> Any:
    from saengine.library.settings import ProjectSettings, default_project_settings

    raw = _read_text(root / "02 Project Settings/project-settings.json")
    if raw is None:
        notes.append("02 Project Settings/project-settings.json not found; using defaults.")
        return default_project_settings(root.name)
    try:
        return ProjectSettings.model_validate_json(raw)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Project settings warning: {_first_line(exc)}; using defaults.")
        return default_project_settings(root.name)


def _load_objects(root: Path, notes: list[str]) -> tuple[Any | None, dict[str, Any]]:
    from saengine.library.objects import ObjectLibrary

    raw = _read_text(root / "04 Objects/objects.json")
    if raw is None:
        notes.append("04 Objects/objects.json not found.")
        return None, {}
    try:
        lib = ObjectLibrary.model_validate_json(raw)
        return lib, {obj.id: obj for obj in lib.objects}
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Objects library error: {_first_line(exc)}")
        return None, {}


def _load_materials(root: Path, notes: list[str]) -> tuple[Any | None, dict[str, Any]]:
    from saengine.library.materials import MaterialLibrary

    raw = _read_text(root / "03 Materials/materials.json")
    if raw is None:
        notes.append("03 Materials/materials.json not found.")
        return None, {}
    try:
        lib = MaterialLibrary.model_validate_json(raw)
        return lib, {mat.id: mat for mat in lib.materials}
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Materials library error: {_first_line(exc)}")
        return None, {}


def _load_building(root: Path, notes: list[str]) -> Any | None:
    from saengine.library.bim import BuildingModel

    raw = _read_text(root / "06 BIM/bim.json")
    if raw is None:
        notes.append("06 BIM/bim.json not found.")
        return None
    try:
        return BuildingModel.model_validate_json(raw)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"BIM model error: {_first_line(exc)}")
        return None


def _load_osmodel(root: Path) -> tuple[Path | None, dict[str, Any] | None]:
    for rel in ("08 FEM/model.osmodel", "08 Analysis/model.osmodel"):
        p = root / rel
        if p.is_file():
            try:
                return p, json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                return p, None
    return None, None


def _results_dir(root: Path) -> Path | None:
    for rel in ("08 FEM/model.results", "08 Analysis/model.results"):
        p = root / rel
        if p.is_dir():
            return p
    return None


def _pack_guard(fn: Any) -> Any:
    """Turns a missing code-pack table into a panel note instead of an engine error.

    Several of these features exist only in some code packs (speed factors k1-k4, peak velocity
    pressure, two-level seismic, ...); for the others the panel says so.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (ValueError, AttributeError, KeyError, LookupError) as error:
            return {
                "unavailable": True,
                "notes": [f"Not available for the active code pack or this project: {error}"],
            }

    return wrapper


def soil_sources(soil_text: str | None, settings_text: str | None = None) -> dict[str, Any]:
    """Where the site class and the allowable bearing pressure come from, for Project Settings.

    Returns ``{"site", "soil", "bearing"}``: ``site`` the info of ``resolve_site_class`` (the
    class the analysis uses and its source), ``soil`` the soil report's own class
    (``soil_site_class``), ``bearing`` ``{"source": "override" | "soilReport" | "none",
    "override", "boreholes", "note"}``.
    """
    from pydantic import ValidationError

    from saengine.library.settings import (
        ProjectSettings,
        default_project_settings,
        resolve_site_class,
        soil_site_class,
    )

    try:
        settings = (
            ProjectSettings.model_validate_json(settings_text)
            if settings_text
            else default_project_settings()
        )
    except ValidationError:
        settings = default_project_settings()
    _, site = resolve_site_class(settings, soil_text)
    soil = site["soil"] if site["soil"] is not None else soil_site_class(soil_text, settings)
    boreholes = soil.get("boreholes", 0)
    override = settings.foundation.allowableBearing
    if override:
        source = "override"
        note = f"qa = {override:g} kPa, the override, for every footing."
    elif boreholes:
        source = "soilReport"
        note = (
            "qa per footing from 1 Soil Report: the lowest of the boreholes within 10 m (else "
            "the nearest), at the footing's founding level, B and L."
        )
    else:
        source = "none"
        note = "No qa: the footings are designed without the bearing check."
    return {
        "site": site,
        "soil": soil,
        "bearing": {
            "source": source,
            "override": override,
            "boreholes": boreholes,
            "note": note,
            "levels": _ground_levels(soil_text, settings.foundation.groundLevel)
            if source == "soilReport"
            else None,
        },
    }


def _ground_levels(soil_text: str | None, finished: float) -> str | None:
    """A note when Project Settings → Foundation's ground level differs (by more than 100 mm)
    from the ground of a borehole: qa is net of the overburden below the borehole's ground."""
    from saengine.ground.report import parse

    report = parse(soil_text or "")
    if isinstance(report, list):
        return None
    differ = [
        f"{bh.id} {report.ground_level(bh) / 1e3:+.2f} m"
        for bh in report.boreholes
        if abs(report.ground_level(bh) - finished) > 100
    ]
    if not differ:
        return None
    return (
        f"The finished ground ({finished / 1e3:+.2f} m) differs from the ground of "
        + ", ".join(differ)
        + ": qa is net of the overburden below each borehole's ground, so fill above it is "
        "taken as a load and a cut is flagged in the footing's notes."
    )


def plot_check(
    soil_text: str | None, floor_plan_text: str | None, objects_text: str | None = None
) -> dict[str, Any]:
    """The plot and its buildable envelope in project mm, and the floor plan's members outside
    them (``saengine.geo.plot.encroachments``): ``{plot, envelope, warnings, problems}``."""
    from saengine.geo.plot import encroachments
    from saengine.ground.report import parse

    report = parse(soil_text or "")
    if isinstance(report, list):
        return {"plot": None, "envelope": None, "warnings": [], "problems": report}
    return encroachments(report.site, floor_plan_text, objects_text)


def _import_substructure() -> None:
    """The first imports of the foundation design's modules (shapely's C extension among them)
    are not safe from two threads at once ("partially initialized module 'shapely'"): done on
    the server's thread before the work goes to a worker, as for section/analyse."""
    import shapely  # noqa: F401

    import saengine.substructure.report
    import saengine.substructure.run  # noqa: F401


def warm_tanks() -> None:
    """Imports the tank and services models ahead of the first request, as the ``warm`` of the
    programs whose model, bill or report has them. It takes seconds, and it binds some of the code
    pack's values on import: here those of the default pack, never those of the project a request is
    for, and none of them counted among the tables that request read (``recording_tables``)."""
    import contextlib

    # Only a head start: when it fails, the request says what is missing.
    with contextlib.suppress(Exception):
        import saengine.library.mep
        import saengine.plumbing.tanks  # noqa: F401


def register_drawing_files(server: Any) -> None:
    """The methods that read and convert drawing files (DWG, PDF, point clouds)."""
    if "cad/convertDwg" in server.protocol.fm.features:
        return
    from saengine.rpc.host import _in_worker, _plain

    @server.feature("cad/convertDwg")
    @_in_worker
    def _convert_dwg(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return convert_dwg(args["path"], args.get("cache"))

    @server.feature("cad/cleanDxf")
    @_in_worker
    def _clean_dxf(params: Any) -> dict[str, Any]:
        from saengine.library.dxf_audit import rpc_clean_dxf

        return rpc_clean_dxf(_plain(params))

    @server.feature("cad/convertPdf")
    @_in_worker  # a dense plan has tens of thousands of paths
    def _convert_pdf(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return convert_pdf(
            args["path"], args.get("page"), args.get("cache"), bool(args.get("pagesOnly"))
        )

    @server.feature("cad/convertPointCloud")  # Alpha 9 L2
    @_in_worker
    def _convert_point_cloud(params: Any) -> dict[str, Any]:
        return convert_point_cloud(_plain(params))

    @server.feature("cad/pointCloudView")
    @_in_worker
    def _point_cloud_view(params: Any) -> dict[str, Any]:
        return point_cloud_view(_plain(params))

    @server.feature("cad/snapPointCloud")
    @_in_worker
    def _snap_point_cloud(params: Any) -> dict[str, Any]:
        return snap_point_cloud(_plain(params))


def register_components(server: Any) -> None:
    """The method that finds the setup's optional components."""
    if "components/list" in server.protocol.fm.features:
        return
    from saengine.rpc.host import _in_worker

    @server.feature("components/list")
    @_in_worker
    def _installer_components(params: Any) -> dict[str, Any]:
        return installer_components()


def register_steel_sections_table(server: Any) -> None:
    """The standard steel section table."""
    if "library/steelSections" in server.protocol.fm.features:
        return

    @server.feature("library/steelSections")
    def _steel_sections(params: Any) -> dict[str, Any]:
        return steel_sections()


def register_mep_systems(server: Any) -> None:
    """The systems of 07 MEP, which every MEP program lists."""
    if "mep/systems" in server.protocol.fm.features:
        return
    from saengine.rpc.host import _plain

    @server.feature("mep/systems")
    def _mep_systems(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return mep_systems(args["projectRoot"], args.get("mepText"))


def register_validation(server: Any) -> None:
    """The check of every part of the project."""
    if "project/validateAll" in server.protocol.fm.features:
        return
    from saengine.rpc.host import _in_worker, _plain

    @server.feature("project/validateAll")
    @_in_worker
    def _project_validate_all(params: Any) -> dict[str, Any]:
        return project_validate_all(_plain(params)["projectRoot"])


def register_soil_sources(server: Any) -> None:
    """Where the site class and the allowable bearing pressure come from."""
    if "soil/sources" in server.protocol.fm.features:
        return
    from saengine.rpc.host import _plain

    @server.feature("soil/sources")
    def _soil_sources(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return soil_sources(args.get("soilText"), args.get("settingsText"))


def register_plot_check(server: Any) -> None:
    """The floor plan against the plot of the soil report."""
    if "soil/plotCheck" in server.protocol.fm.features:
        return
    from saengine.rpc.host import _in_worker, _plain

    @server.feature("soil/plotCheck")
    @_in_worker
    def _soil_plot_check(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return plot_check(args.get("soilText"), args.get("floorPlanText"), args.get("objectsText"))


def ssi_compare(project_root: str) -> dict[str, Any]:
    """Fixed base against soil springs (see ``saengine.fem.ssi_compare.compare``)."""
    from saengine.fem.ssi_compare import compare

    return _mep_call(lambda: compare(project_root))


def mesh_check(project_root: str) -> dict[str, Any]:
    """The mesh convergence check of Run All (``saengine.fem.mesh_check``): the beams' gravity
    end moments on the project's mesh and on one twice as coarse, written to ``08 FEM/
    model.results/mesh-check.json``; ``{"skipped": why}`` when the project needs none,
    ``{"problems"}`` when it could not be run; ``{"implausible": why}`` when the results are not
    plausible (:mod:`saengine.fem.results_check`; Run All fails its analysis step)."""
    from saengine.fem import mesh_check as mc
    from saengine.fem.results_check import implausible

    root = Path(project_root)
    # W4B-1: the results' plausibility first (Run All fails its analysis step on it).
    problem = implausible(root / "08 FEM" / "model.osmodel", root / "08 FEM" / "model.results")
    if problem:
        return {"implausible": problem}
    try:
        why = mc.needs_check(root)
        if why is not None:
            return {"skipped": why}
        result = mc.project_mesh_convergence(root)
    except (OSError, ValueError, KeyError) as error:
        return {"problems": [f"mesh check: {_first_line(error)}"]}
    folder = root / "08 FEM" / "model.results"
    if folder.is_dir():
        (folder / mc.MESH_CHECK_FILE).write_text(mc.dumps(result), encoding="utf-8")
    return result


def design_required(
    out_dir: str, project_path: str, options: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The reinforcement every designed element requires (``saengine.fem.design_gathering.design_required``),
    kept beside the results while the project does not change
    (:mod:`saengine.pipeline.design_mode`)."""
    from saengine.pipeline.design_mode import required

    return required(out_dir, project_path, options)


def _substructure_problem(error: Exception) -> dict[str, Any]:
    from pydantic import ValidationError

    if isinstance(error, ValidationError):
        return {"problems": _messages(error, "9 Substructure")}
    return {"problems": [str(error) or type(error).__name__]}


def substructure_size(
    project_root: str, columns: list[str] | None = None, substructure_text: str | None = None
) -> dict[str, Any]:
    """Footings proposed for ``columns`` (default: the columns without a foundation) from the
    reactions and the soil report, with the editor's substructure ``substructure_text`` when
    given: ``{"foundations", "designs", "notes"}`` or ``{"problems"}``."""
    from saengine.substructure.context import Skip, load_context
    from saengine.substructure.sizing import propose

    try:
        return propose(
            load_context(project_root, substructure_text=substructure_text), columns=columns
        )
    except Skip as reason:  # no analysis results yet
        return {"foundations": [], "designs": [], "notes": [f"Nothing sized: {reason}."]}
    except ValueError as error:
        return _substructure_problem(error)
