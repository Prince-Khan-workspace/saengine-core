"""The storeys' displacements, loads and shears of an analysis run."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

#: Level tolerance [m]: a node within it of a level is on the level.
LEVEL_TOLERANCE = 1e-3


def _code(case_name: str) -> str:
    return case_name.split(":")[0].strip()


def _level_nodes(project: dict[str, Any], levels: list[float]) -> list[list[int]]:
    """The nodes on each level."""
    out: list[list[int]] = [[] for _ in levels]
    for node in project.get("nodes", []):
        c = node.get("coords", [])
        if len(c) < 3:
            continue
        for k, z in enumerate(levels):
            if abs(float(c[2]) - z) <= LEVEL_TOLERANCE:
                out[k].append(node["id"])
                break
    return out


def _pattern_loads(project: dict[str, Any], analysis: dict[str, Any] | None) -> list[tuple]:
    """``(z, fx, fy)`` of every nodal load of a static analysis's patterns."""
    from saengine.structural.results import case_pattern_ids

    coords = {n["id"]: n["coords"] for n in project.get("nodes", [])}
    patterns = {p["id"]: p for p in project.get("load_patterns", [])}
    loads = []
    for pid in case_pattern_ids(analysis):
        for load in patterns.get(pid, {}).get("nodal_loads", []):
            c = coords.get(load.get("node_id"))
            forces = load.get("forces") or []
            if c is None or len(c) < 3 or len(forces) < 2:
                continue
            if forces[0] or forces[1]:
                loads.append((float(c[2]), float(forces[0]), float(forces[1])))
    return loads


def _storey_loads(
    loads: list[tuple[float, float, float]], levels: list[float]
) -> tuple[np.ndarray, np.ndarray]:
    """Forces at each level in X and Y (each load at the nearest level)."""
    fx, fy = np.zeros(len(levels)), np.zeros(len(levels))
    if not loads or not levels:
        return fx, fy
    values = np.asarray(loads, dtype=float).reshape(-1, 3)
    # The nearest level of each load (the first of two as near, as argmin gives).
    k = np.abs(values[:, :1] - np.asarray(levels, dtype=float)[None, :]).argmin(axis=1)
    np.add.at(fx, k, values[:, 1])
    np.add.at(fy, k, values[:, 2])
    return fx, fy


def _shears(forces: np.ndarray) -> np.ndarray:
    """Storey shear of each storey (above level k-1, below k) from the level forces: the sum of
    the forces at and above its top level. Index k-1 for storey k."""
    return np.cumsum(forces[::-1])[::-1][1:]


def _displacements(
    disp: dict[int, np.ndarray], level_nodes: list[list[int]]
) -> list[dict[str, float | None]]:
    """Per level the largest (by magnitude, signed) and mean displacement in X and Y."""
    out = []
    for nodes in level_nodes:
        rows = np.array([disp[n][:2] for n in nodes if n in disp], dtype=float)
        if not len(rows):
            out.append({"maxX": None, "maxY": None, "avgX": None, "avgY": None})
            continue
        ix, iy = int(np.argmax(np.abs(rows[:, 0]))), int(np.argmax(np.abs(rows[:, 1])))
        out.append(
            {
                "maxX": float(rows[ix, 0]),
                "maxY": float(rows[iy, 1]),
                "avgX": float(rows[:, 0].mean()),
                "avgY": float(rows[:, 1].mean()),
            }
        )
    return out


def _derivation_summary(project: dict[str, Any], project_path: str | Path) -> dict[str, Any]:
    """The kept derivation's code values of this model (the periods the base shear used)."""
    try:
        from saengine.structural.derivation import kept_derivation

        kept = kept_derivation(Path(project_path).resolve().parent.parent, project)
    except Exception:  # noqa: BLE001 - no periods: the stricter drift limit
        return {}
    return dict(kept.summary) if kept is not None else {}
