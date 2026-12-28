"""Reading the results of an analysis run: its manifest, the last step of a case and the section
forces along the members."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from saengine.structural.end_zones import element_offsets
from saengine.structural.model_basics import local_axes

STATIONS = 11


_FRAME_TYPES = {"ElasticBeamColumn", "ForceBeamColumn", "DispBeamColumn", "BeamWithHinges"}


@dataclass
class _Element:
    id: int
    name: str
    i: int
    j: int
    length: float
    axes: np.ndarray  # rows x, y, z
    ei_y: float | None  # bending stiffness for deflection in local y (E·Iz)
    ei_z: float | None  # for deflection in local z (E·Iy)
    rigid: tuple[float, float] = (0.0, 0.0)  # lengths of the rigid zones at i and j


def _elements(project: dict[str, Any]) -> list[_Element]:
    coords = {n["id"]: np.asarray(n["coords"], dtype=float) for n in project.get("nodes", [])}
    sections = {s["id"]: s for s in project.get("sections", [])}
    result = []
    for e in project.get("elements", []):
        nodes = e.get("nodes", [])
        if e.get("type") not in _FRAME_TYPES or len(nodes) != 2:
            continue
        a, b = coords.get(nodes[0]), coords.get(nodes[1])
        if a is None or b is None or len(a) < 3 or np.linalg.norm(b - a) < 1e-12:
            continue
        section = sections.get(e.get("section_id"), {})
        modulus = section.get("E")
        result.append(
            _Element(
                id=e["id"],
                name=e.get("name") or str(e["id"]),
                i=nodes[0],
                j=nodes[1],
                length=float(np.linalg.norm(b - a)),
                axes=np.array(local_axes(a, b, e.get("vecxz"))),
                ei_y=modulus * section["Iz"] if modulus and section.get("Iz") else None,
                ei_z=modulus * section["Iy"] if modulus and section.get("Iy") else None,
                rigid=element_offsets(e),
            )
        )
    return result


def element_section_forces(
    element: _Element, end_forces: np.ndarray, load: np.ndarray
) -> np.ndarray:
    """Section forces N, Vy, Vz, T, My, Mz at each station, shape (STATIONS, 6).

    ``end_forces``: OpenSees ``localForce`` (12 values, forces of the nodes on the element);
    the forces are those of the part beyond the cut on the part ``[0, x]`` (tension positive).
    At ``x = L`` they equal the end forces at ``j``.
    """
    f, m = end_forces[0:3], end_forces[3:6]
    x = np.linspace(0.0, element.length, STATIONS)
    forces = -(f[None, :] + np.outer(x, load))
    moments = -(
        m[None, :]
        + np.column_stack([np.zeros_like(x), x * f[2], -x * f[1]])
        + np.column_stack([np.zeros_like(x), load[2] * x**2 / 2, -load[1] * x**2 / 2])
    )
    return np.column_stack([forces, moments])


def element_section_forces_many(
    lengths: np.ndarray, end_forces: np.ndarray, loads: np.ndarray
) -> np.ndarray:
    """:func:`element_section_forces` of many elements at once, shape (elements, STATIONS, 6):
    ``lengths`` (n,), ``end_forces`` (n, 12), ``loads`` (n, 3); element by element the same
    operations in the same order (lengths > 0: linspace takes another path at a zero one)."""
    f, m = end_forces[:, None, 0:3], end_forces[:, None, 3:6]
    x = np.linspace(0.0, lengths, STATIONS, axis=1)
    load = loads[:, None, :]
    forces = -(f + x[:, :, None] * load)
    zero = np.zeros_like(x)
    moments = -(
        m
        + np.stack([zero, x * f[..., 2], -x * f[..., 1]], axis=2)
        + np.stack([zero, load[..., 2] * x**2 / 2, -load[..., 1] * x**2 / 2], axis=2)
    )
    return np.concatenate([forces, moments], axis=2)


def case_pattern_ids(analysis: dict[str, Any] | None, stages: int | None = None) -> list[int]:
    """The load patterns of a static analysis; of a staged one, those of its stages (the first
    ``stages`` of them, all when None)."""
    if analysis is None:
        return []
    if "stages" in analysis:
        chosen = analysis["stages"] if stages is None else analysis["stages"][:stages]
        return [pid for stage in chosen for pid in stage.get("pattern_ids", [])]
    return list(analysis.get("pattern_ids", []))


def _case_loads(
    project: dict[str, Any], analysis_id: int, stages: int | None = None
) -> dict[int, np.ndarray]:
    """Uniform local loads (wx, wy, wz) per element of a static analysis's patterns (of a
    staged analysis, the patterns of its first ``stages`` stages; all when None)."""
    analysis = next((a for a in project.get("analyses", []) if a.get("id") == analysis_id), None)
    patterns = {p["id"]: p for p in project.get("load_patterns", [])}
    loads: dict[int, np.ndarray] = {}
    for pattern_id in case_pattern_ids(analysis, stages):
        for load in patterns.get(pattern_id, {}).get("element_loads", []):
            total = loads.setdefault(load["element_id"], np.zeros(3))
            total += [load.get("wx", 0.0), load.get("wy", 0.0), load.get("wz", 0.0)]
    return loads


def _last(group: dict[int, Any], key: int, width: int) -> np.ndarray:
    rows = group.get(key)
    if rows is None or not len(rows):
        return np.zeros(width)
    value = np.zeros(width)
    row = np.asarray(rows[-1], dtype=float)[:width]
    value[: len(row)] = row
    return value


def _manifest(out_dir: str | Path) -> dict[str, Any] | None:
    from opensees_studio.services.result_store import load_manifest

    try:
        return load_manifest(out_dir)
    except (OSError, ValueError):
        return None


def results_stale(out_dir: str | Path, project_path: str | Path) -> bool:
    """Whether the run in ``out_dir`` was computed from another model than the one at
    ``project_path`` now: by the per-case stamps the runner keeps (``case-stamps.json``, the
    model without its meta and cases plus each case) when there are any, else by the files'
    times (the model written after the run's manifest). A model written again unchanged (a
    derivation that changed nothing it holds) keeps its results current."""
    import json

    out, model = Path(out_dir), Path(project_path)
    manifest = out / "manifest.json"
    if not manifest.is_file() or not model.is_file():
        return False
    try:
        kept = json.loads((out / "case-stamps.json").read_text(encoding="utf-8"))
        cases = {int(k): v for k, v in (kept.get("cases") or {}).items()}
    except (OSError, ValueError, AttributeError, TypeError):
        cases = {}
    if cases:
        try:
            from opensees_studio.run import case_stamps
            from opensees_studio.services.persistence import load_project

            project = load_project(model)
            now = case_stamps(project, [c for c in project.analyses if c.id in cases])
        except Exception:  # noqa: BLE001 - unreadable: judged by the files' times
            now = None
        if now is not None:
            return any(now.get(cid) != stamp for cid, stamp in cases.items())
    return model.stat().st_mtime > manifest.stat().st_mtime


def _code(case_name: str) -> str:
    return case_name.split(":")[0].strip()


_cache_lock = threading.Lock()


#: The results read of the last run: (results folder, manifest mtime) -> case id -> results.
_cache: dict[tuple[str, float], dict[int, Any]] = {}


def load_cached(entry: dict[str, Any], out_dir: str | Path) -> Any:
    """``load_results`` of a case, kept while the run (its manifest) stays the same: the charts,
    the tables and the member windows read the same cases one after the other."""
    from opensees_studio.services.result_store import load_results

    folder = Path(out_dir).resolve()
    try:
        stamp = (str(folder), (folder / "manifest.json").stat().st_mtime)
    except OSError:
        return load_results(entry, out_dir)
    with _cache_lock:
        cases = _cache.get(stamp)
        if cases is None:
            _cache.clear()  # one run at a time: the results are large
            cases = _cache[stamp] = {}
        found = cases.get(int(entry["case_id"]))
    if found is None:
        found = load_results(entry, out_dir)
        with _cache_lock:
            if stamp in _cache:
                _cache[stamp][int(entry["case_id"])] = found
    return found
