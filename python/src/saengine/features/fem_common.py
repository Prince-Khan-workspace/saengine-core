"""Shared IO, model/results loading, parsing, and export helpers for FEM features."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from saengine.codes import context as code_context
from saengine.features import FeatureContext, FeatureInputError
from saengine.report.clauses import in_force

STALE = "The model changed after this run: these are the old model's results. Run the analysis."


def require_root(ctx: FeatureContext, purpose: str = "this feature") -> Path:
    """Return the open project root Path or raise FeatureInputError."""
    if ctx.root is None or not ctx.root.exists():
        raise FeatureInputError(f"Open a project folder before running {purpose}.")
    return ctx.root


def load_settings(ctx: FeatureContext) -> Any:
    """Return ProjectSettings from the open project or defaults."""
    return ctx.settings()


def load_bim(ctx: FeatureContext) -> Any | None:
    """Return validated BuildingModel from 06 BIM/bim.json, or None."""
    raw = ctx.raw("bim")
    if raw is None:
        return None
    from saengine.library.bim import BuildingModel

    try:
        return BuildingModel.model_validate(raw)
    except ValueError:
        return None


def load_objects(ctx: FeatureContext) -> tuple[Any | None, dict[str, Any]]:
    """Return (ObjectLibrary, {id: ObjectType}) from 04 Objects/objects.json."""
    raw = ctx.raw("objects")
    if raw is None:
        return None, {}
    from saengine.library.objects import ObjectLibrary

    try:
        lib = ObjectLibrary.model_validate(raw)
        return lib, {obj.id: obj for obj in lib.objects}
    except ValueError:
        return None, {}


def load_materials(ctx: FeatureContext) -> tuple[Any | None, dict[str, Any]]:
    """Return (MaterialLibrary, {id: Material}) from 03 Materials/materials.json."""
    raw = ctx.raw("materials")
    if raw is None:
        return None, {}
    from saengine.library.materials import MaterialLibrary

    try:
        lib = MaterialLibrary.model_validate(raw)
        return lib, {mat.id: mat for mat in lib.materials}
    except ValueError:
        return None, {}


def optional_osmodel(ctx: FeatureContext) -> tuple[Path | None, dict[str, Any] | None]:
    """Return (path, parsed dict) for 08 FEM/model.osmodel if present, else (None, None)."""
    if ctx.root is None or not ctx.root.exists():
        return None, None
    for rel in ("08 FEM/model.osmodel", "08 Analysis/model.osmodel"):
        path = ctx.root / rel
        if path.is_file():
            try:
                return path, json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return path, None
    return None, None


def require_osmodel(ctx: FeatureContext) -> tuple[Path, dict[str, Any]]:
    """Return (path, parsed dict) for 08 FEM/model.osmodel or raise FeatureInputError."""
    require_root(ctx, "reading the analysis model")
    path, model = optional_osmodel(ctx)
    if path is None or model is None:
        raise FeatureInputError("Derive the analysis model first (08 FEM/model.osmodel not found).")
    return path, model


def results_dir(ctx: FeatureContext) -> Path | None:
    """Return the existing results directory (08 FEM/model.results) if it has a manifest."""
    if ctx.root is None or not ctx.root.exists():
        return None
    for rel in ("08 FEM/model.results", "08 Analysis/model.results"):
        folder = ctx.root / rel
        manifest = folder / "manifest.json"
        if folder.is_dir() and manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("cases"):
                    return folder
            except (OSError, ValueError):
                continue
    return None


def require_results(ctx: FeatureContext) -> tuple[Path, Path]:
    """Return (results_dir, model_path) or raise FeatureInputError('Run the analysis first.')."""
    out_dir = results_dir(ctx)
    model_path, _ = optional_osmodel(ctx)
    if out_dir is None:
        raise FeatureInputError("Run the analysis first.")
    if model_path is None:
        model_path = out_dir.parent / "model.osmodel"
    ctx._cache["results"] = (out_dir, model_path)
    return out_dir, model_path


#: The last answer of :func:`stale_results` and the files it was for: it reads the whole model.
_judged: tuple[Any, bool] = (None, False)


def stale_results(ctx: FeatureContext) -> list[str]:
    """The warning when the model changed after the run whose results the feature has read."""
    global _judged
    used = ctx._cache.get("results")
    if used is None:
        return []
    out_dir, model_path = used
    files = (model_path, out_dir / "manifest.json", out_dir / "case-stamps.json")
    stamp = tuple((str(f), f.stat().st_mtime_ns if f.is_file() else None) for f in files)
    judged = _judged
    if judged[0] != stamp:
        from saengine.fem import display

        judged = _judged = (stamp, display.results_stale(out_dir, model_path))
    return [STALE] if judged[1] else []


def load_manifest(out_dir: Path) -> dict[str, Any]:
    """Read manifest.json from ``out_dir``."""
    try:
        return json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FeatureInputError(f"Cannot read analysis manifest: {exc}") from exc


def require_cfd_results(ctx: FeatureContext) -> dict[str, Any]:
    """Load 08 FEM/cfd-wind/results.json or raise FeatureInputError."""
    from saengine.fem.cfd_wind import RESULTS, post

    if ctx.root is None or not ctx.root.exists():
        raise FeatureInputError("Run the analysis first.")
    data = post.read_results(ctx.root / RESULTS)
    if data is None or not data.get("directions"):
        raise FeatureInputError("Run the analysis first.")
    return data


def load_stm_file(ctx: FeatureContext) -> list[Any]:
    """Return list of StmModel from 08 FEM/strut-and-tie.json when present, else []."""
    if ctx.root is None or not ctx.root.exists():
        return []
    from saengine.library.strut_and_tie import FILE_NAME, StrutAndTieFile

    for folder in ("08 FEM", "08 Analysis"):
        path = ctx.root / folder / FILE_NAME
        if path.is_file():
            try:
                parsed = StrutAndTieFile.model_validate_json(path.read_text(encoding="utf-8"))
                return list(parsed.models)
            except (OSError, ValueError):
                return []
    return []


def resolve_stm_model(
    ctx: FeatureContext,
    template_kind: str = "deepBeam",
    params: dict[str, float] | None = None,
) -> tuple[Any, str]:
    """Return (StmModel, source_label) from project file or template."""
    from saengine.design import stm_model

    models = load_stm_file(ctx)
    if models and template_kind in ("project", "auto", ""):
        return models[0], "Project 08 FEM/strut-and-tie.json"
    if template_kind == "project":
        raise FeatureInputError("Create a strut-and-tie model first (08 FEM/strut-and-tie.json).")
    if models and template_kind == "fromProject":
        return models[0], "Project 08 FEM/strut-and-tie.json"
    kind = template_kind if template_kind in stm_model.TEMPLATES else "deepBeam"
    return stm_model.template(kind, params or {}), f"Template ({kind})"


def building_height_m(
    building: Any | None = None,
    osmodel: dict[str, Any] | None = None,
    fallback: float = 12.0,
) -> float:
    """Estimate building height [m] from BIM stories, osmodel nodes, or fallback."""
    if building is not None and getattr(building, "stories", None):
        elevs = [float(getattr(s, "elevation", 0.0) or 0.0) for s in building.stories]
        tops = [
            float(getattr(s, "elevation", 0.0) or 0.0) + float(getattr(s, "height", 0.0) or 0.0)
            for s in building.stories
        ]
        peak = max(elevs + tops)
        base = min(elevs)
        span = peak - base
        if span > 0:
            return span / 1000.0 if peak > 200.0 else span
    if osmodel and osmodel.get("nodes"):
        zs = [float(n["coords"][2]) for n in osmodel["nodes"] if len(n.get("coords") or []) >= 3]
        if zs:
            span = max(zs) - min(zs)
            if span > 0:
                return span
    return fallback


def building_plan_dims_m(
    building: Any | None = None,
    osmodel: dict[str, Any] | None = None,
    fallback: tuple[float, float] = (18.0, 12.0),
) -> tuple[float, float]:
    """Return (width_x_m, depth_y_m) from BIM elements or osmodel nodes."""
    xs: list[float] = []
    ys: list[float] = []
    if building is not None:
        for el in getattr(building, "elements", None) or []:
            pos = getattr(el, "position", None)
            if pos and len(pos) >= 2:
                xs.append(float(pos[0]) / 1000.0)
                ys.append(float(pos[1]) / 1000.0)
            for key in ("start", "end"):
                pt = getattr(el, key, None)
                if pt and len(pt) >= 2:
                    xs.append(float(pt[0]) / 1000.0)
                    ys.append(float(pt[1]) / 1000.0)
    if not xs and osmodel:
        for n in osmodel.get("nodes", []):
            c = n.get("coords") or []
            if len(c) >= 2:
                xs.append(float(c[0]))
                ys.append(float(c[1]))
    if len(xs) >= 2 and len(ys) >= 2:
        dx = max(xs) - min(xs)
        dy = max(ys) - min(ys)
        if dx > 0.5 and dy > 0.5:
            return dx, dy
    return fallback


def _site_value(settings: Any, key: str, what: str) -> float:
    from saengine.library.settings import derived

    value = derived(settings)[key]
    if value is None:
        raise FeatureInputError(f"The site has no {what}: choose its location in Project Settings.")
    return value


def seismic_site(settings: Any) -> tuple[str, float, float, float]:
    """(site class, zone coefficient Z, R, importance) as the analysis takes them."""
    return (
        settings.site.siteClass,
        _site_value(settings, "Z", "seismic zone"),
        float(_site_value(settings, "R", "response modification factor")),
        float(_site_value(settings, "seismicImportance", "importance factor")),
    )


def elastic_spectrum(period: float, site_class: str, z: Any, damping: float | None = None) -> float:
    """The site's elastic spectral acceleration [g] at the design level: the design spectrum
    with neither reduction nor importance, as the analysis forms it. Call it in the project's
    code pack (``in_force``)."""
    from saengine.fem import loads

    return loads.design_acceleration(period, site_class, z, 1.0, 1.0, damping=damping)


def wind_site(settings: Any) -> tuple[float, float, str]:
    """(basic wind speed [m/s], importance, exposure) as the analysis takes them."""
    return (
        float(_site_value(settings, "windSpeed", "basic wind speed")),
        float(_site_value(settings, "windImportance", "importance factor")),
        settings.wind.exposure,
    )


def concrete_rebar_defaults(ctx: FeatureContext) -> tuple[float, float]:
    """Return (fc_mpa, fy_mpa) from project materials or sensible defaults."""
    _, mats = load_materials(ctx)
    fc, fy = 28.0, 420.0
    for mat in mats.values():
        if getattr(mat, "concrete", None) is not None and getattr(mat.concrete, "fc", None):
            fc = float(mat.concrete.fc)
            break
    for mat in mats.values():
        if getattr(mat, "rebar", None) is not None and getattr(mat.rebar, "fy", None):
            fy = float(mat.rebar.fy)
            break
    return fc, fy


def steel_defaults(ctx: FeatureContext) -> tuple[float, float]:
    """Return (fy_mpa, fu_mpa) from project materials or sensible defaults."""
    _, mats = load_materials(ctx)
    fy, fu = 250.0, 410.0
    for mat in mats.values():
        if getattr(mat, "steel", None) is not None and getattr(mat.steel, "fy", None):
            fy = float(mat.steel.fy)
            fu = float(getattr(mat.steel, "fu", None) or 1.25 * fy)
            break
    return fy, fu


def export_fem_file(ctx: FeatureContext, filename: str, content: str | bytes) -> Path:
    """Write an export file into ``08 FEM/exports/<filename>`` and return its path."""
    root = require_root(ctx, "exporting FEM outputs")
    folder = (root / "08 FEM" / "exports").resolve()
    target = (folder / filename).resolve()
    if target == folder or not target.is_relative_to(folder):
        raise FeatureInputError(f"'{filename}' is not a file name for the project's exports.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    return target


def parse_numbers(raw: str, label: str = "Values") -> list[float]:
    """Parse comma, semicolon, or whitespace separated numbers."""
    tokens = [t for t in re.split(r"[\s,;]+", raw.strip()) if t]
    if not tokens:
        raise FeatureInputError(f"Enter at least one numeric value for {label}.")
    out: list[float] = []
    for tok in tokens:
        try:
            val = float(tok)
        except ValueError as exc:
            raise FeatureInputError(f"{label}: {tok!r} is not a valid number.") from exc
        if not math.isfinite(val):
            raise FeatureInputError(f"{label}: values must be finite.")
        out.append(val)
    return out


def parse_pairs(raw: str, label: str = "Pairs") -> list[tuple[float, float]]:
    """Parse ``x, y`` numeric pairs from lines or semicolon-separated text."""
    pairs: list[tuple[float, float]] = []
    for chunk in re.split(r"[\r\n;]+", raw.strip()):
        s = chunk.strip()
        if not s:
            continue
        parts = [p for p in re.split(r"[\s,]+", s) if p]
        if len(parts) < 2:
            raise FeatureInputError(f"{label}: each entry needs two numbers, got {s!r}.")
        try:
            x, y = float(parts[0]), float(parts[1])
        except ValueError as exc:
            raise FeatureInputError(f"{label}: invalid number in {s!r}.") from exc
        if not (math.isfinite(x) and math.isfinite(y)):
            raise FeatureInputError(f"{label}: values must be finite.")
        pairs.append((x, y))
    if not pairs:
        raise FeatureInputError(f"Enter at least one pair for {label}.")
    return pairs


def parse_series(raw: str, dt: float = 0.02, label: str = "Signal") -> tuple[float, np.ndarray]:
    """Parse a 1D signal (comma/space values) or ``t, y`` pairs into (dt, y_array)."""
    if dt <= 0:
        raise FeatureInputError("Time step dt must be positive.")
    text = raw.strip()
    if ";" in text or ("\n" in text and "," in text):
        pairs = parse_pairs(text, label)
        ts = np.array([p[0] for p in pairs], dtype=float)
        ys = np.array([p[1] for p in pairs], dtype=float)
        dt_eff = float(np.median(np.diff(ts))) if len(ts) > 1 and np.all(np.diff(ts) > 0) else dt
        return dt_eff, ys
    vals = parse_numbers(text, label)
    return float(dt), np.array(vals, dtype=float)


def active_pack_name(ctx: FeatureContext) -> str:
    """Return active code pack display name inside ``in_force``."""
    with in_force(ctx.root):
        return str(code_context.code_name())


def format_json(data: Any) -> str:
    """Serialize data as formatted JSON."""
    return json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"


def combination_pairs(items: Any) -> list[tuple[str, dict[str, float]]]:
    """(name, factors) of the engine's combinations: pairs, (name, factors, source) triples or
    DesignCombination objects."""
    pairs = []
    for item in items:
        if isinstance(item, tuple):
            pairs.append((str(item[0]), dict(item[1])))
        else:
            pairs.append((str(item.name), dict(item.factors)))
    return pairs
