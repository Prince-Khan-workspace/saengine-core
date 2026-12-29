"""The measuring rules quantities, cost and detailing share."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import MultiPolygon, Polygon

from saengine.library import objects as o

STOCK_LENGTH = 12_000.0  # mm: one lap for every full stock length of bar


LAP = 40  # lap length [bar diameters]


HOOK = 10  # extension of a 135° hook [bar diameters]


SAND_DENSITY = 1600.0  # kg/m³, loose


STONE_DENSITY = 1450.0  # kg/m³, loose stone chips


CFT = 35.3147  # cubic feet per m³


#: Groups in the order of the bill, with the letter of their item codes.
GROUPS: dict[str, str] = {
    "earthwork": "E",
    "concrete": "C",
    "masonry": "M",
    "finishes": "A",
    "furniture": "FF",
    "reinforcement": "R",
    "formwork": "F",
    "steel": "S",
    "composite": "SC",  # alpha 9 P8: shear studs and steel deck (not in the steel's kg)
    "special": "SX",  # alpha 9 L7: structural glass, membrane fabric and cables
    "mep": "P",
    "materials": "MT",
}


def bar_mass(dia: float) -> float:
    """Mass of a bar [kg/m] of size ``dia`` [mm]: the code pack's nominal mass of the size
    (alpha 9 C26, :func:`saengine.codes.bars.bar_mass`), else d²/162 (7850 kg/m³)."""
    from saengine.codes.bars import bar_mass as pack_bar_mass

    return pack_bar_mass(dia)


def bar_length(length: float, dia: float) -> float:
    """A bar of ``length`` [mm] with a lap of 40 d at every joint between 12 m stock bars [mm]:
    none up to 12 m, one up to 24 m, ..."""
    joints = max(math.ceil(length / STOCK_LENGTH - 1e-9) - 1, 0)
    return length + joints * LAP * dia


def transverse_length(section: Polygon, cover: float, bars: o.Transverse, length: float) -> float:
    """Total length [mm] of the stirrups, ties or spiral of a section over ``length`` [mm]."""
    inner = section.buffer(-(cover + bars.dia / 2), join_style="mitre")
    if isinstance(inner, MultiPolygon):
        inner = max(inner.geoms, key=lambda p: p.area)
    if inner.is_empty or length <= 0:
        return 0.0
    loop = inner.exterior.length
    if bars.type == "spiral":
        return length / bars.spacing * math.hypot(loop, bars.spacing)
    count = math.floor(length / bars.spacing + 1e-9) + 1
    hooks = 2 * HOOK * bars.dia
    _, ymin, _, ymax = inner.bounds
    tie = ymax - ymin + hooks
    one = (loop + hooks if bars.legs >= 2 else tie) + max(bars.legs - 2, 0) * tie
    return count * one


def wall_spandrels(length: float, height: float, openings: list[Any]) -> list[tuple[float, float]]:
    """(clear span, depth) [mm] of the spandrels over the openings of a wall ``length`` by
    ``height`` that split it into piers (:func:`wall_piers`) with a pier on each side and the
    wall above them: the coupling beams that a wall type's diagonal bars reinforce."""
    from saengine.design.wall_forces import MIN_OPENING

    out = []
    for w in openings:
        start, end = max(float(w.offset), 0.0), min(float(w.offset + w.width), length)
        head = min(float(w.sill + w.height), height)
        if head - max(float(w.sill), 0.0) < MIN_OPENING * height - 1e-6 or end <= start:
            continue
        if start <= 1e-6 or end >= length - 1e-6 or height - head <= 1e-6:
            continue
        out.append((end - start, height - head))
    return out


def wall_pier_parts(
    length: float, height: float, thickness: float, openings: list[Any]
) -> list[tuple[float, float]]:
    """(lw, clear height) [mm] of the wall piers of a wall ``length`` by ``height`` and
    ``thickness`` beside its openings (:func:`saengine.design.walls.pier_segments`, the pack's
    proportions of :func:`saengine.design.walls.pier_kind`): where a wall type's pier hoops go."""
    from saengine.design import walls as W

    return [
        (s["lw"], s["clear"])
        for s in W.pier_segments(length, height, openings)
        if s["bounded"] and W.pier_kind(s["lw"], thickness, s["clear"]) != "wall"
    ]


def estimating() -> Any:
    """Walk 4 (W4A-18): the estimating values of the code pack in force (its manifest's
    ``estimating``: the US pack's 94 lb bag), else the defaults (50 kg bags, IS 456 mixes)."""
    from saengine.codes import context as code_context
    from saengine.codes.manifest import Estimating

    try:
        found = getattr(code_context.current().info, "estimating", None)
    except Exception:  # noqa: BLE001 - no pack: the defaults
        found = None
    return found if found is not None else Estimating()
