"""The holes the services cut in the building model before it is analysed."""

from __future__ import annotations

import math
from collections.abc import Sequence

from shapely.geometry import Polygon
from shapely.geometry import box as shapely_box

from saengine.library.bim import BuildingModel, SlabElement, SlabOpening, WallElement, WallOpening
from saengine.library.mep import MepModel
from saengine.services.geometry import bounded_id, is_rectangle


def _in_opening(point: Sequence[float], opening: SlabOpening) -> bool:
    t = math.radians(opening.rotation)
    dx, dy = point[0] - opening.x, point[1] - opening.y
    u = dx * math.cos(t) + dy * math.sin(t)
    v = -dx * math.sin(t) + dy * math.cos(t)
    return abs(u) < opening.xDim / 2 and abs(v) < opening.yDim / 2


def analysis_openings(
    building: BuildingModel, mep: MepModel
) -> tuple[list[SlabOpening], list[WallOpening], list[str]]:
    """The slab and wall openings MEP adds to the analysis model: each shaft through the slabs
    of the stories above the one it starts at up to its top story, and the openings (not the
    sleeves) of ``mep`` in slabs and walls, unless the building model already has an opening
    there. Shafts become the rectangle bounding their outline (exact for rectangles, larger for
    other shapes), circular openings the square around them. Returns (slab openings, wall
    openings, notes)."""
    levels = {s.id: s.elevation for s in building.stories}
    slabs = [e for e in building.elements if isinstance(e, SlabElement)]
    elements = {e.id: e for e in building.elements}
    taken = {o.id for o in building.additions.all()} | set(elements)
    existing: dict[str, list[SlabOpening]] = {}
    for o in building.additions.slabOpenings:
        existing.setdefault(o.host, []).append(o)
    slab_openings: list[SlabOpening] = []
    wall_openings: list[WallOpening] = []
    notes: list[str] = []

    def new_id(base: str) -> str:
        candidate, k = bounded_id(base), 2
        while candidate in taken:
            candidate, k = bounded_id(base, f"-{k}"), k + 1
        taken.add(candidate)
        return candidate

    for shaft in mep.shafts:
        if shaft.fromStory not in levels or shaft.toStory not in levels:
            notes.append(f"{shaft.id}: unknown story; the shaft is not cut into the floors")
            continue
        low, high = levels[shaft.fromStory], levels[shaft.toStory]
        xs = [p[0] for p in shaft.outline]
        ys = [p[1] for p in shaft.outline]
        if not is_rectangle(shaft.outline) or len(shaft.outline) != 4:
            notes.append(f"{shaft.id}: not a rectangle; cut as the rectangle around its outline")
        rectangle = shapely_box(min(xs), min(ys), max(xs), max(ys))
        crossed: dict[float, list[str]] = {}
        for slab in slabs:
            if not (low + 1.0 < slab.elevation < high + 1.0):
                continue
            # Each slab the shaft reaches loses the part of the shaft over it (the bounding box
            # of that part: exact for rectangular slabs), so a shaft across two slabs cuts both.
            part = rectangle.intersection(Polygon([(p[0], p[1]) for p in slab.boundary]))
            if part.is_empty or part.area < 1.0:
                continue
            x0, y0, x1, y1 = part.bounds
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if any(_in_opening((cx, cy), o) for o in existing.get(slab.id, [])):
                continue  # the building model has the hole already
            crossed.setdefault(slab.elevation, []).append(slab.id)
            slab_openings.append(
                SlabOpening(
                    id=new_id(f"{shaft.id}.{slab.id}"),
                    host=slab.id,
                    x=cx,
                    y=cy,
                    xDim=x1 - x0,
                    yDim=y1 - y0,
                )
            )
        for ids in crossed.values():
            if len(ids) > 1:
                notes.append(
                    f"{shaft.id}: across slabs {', '.join(ids)}; each is cut where the shaft is"
                )
                break
    for opening in mep.openings:
        if opening.kind != "opening":
            continue  # sleeves are too small to matter in the analysis
        host = elements.get(opening.host)
        width, height = opening.size
        p = opening.position
        if isinstance(host, SlabElement) and p.x is not None and p.y is not None:
            if any(_in_opening((p.x, p.y), o) for o in existing.get(host.id, [])):
                continue
            slab_openings.append(
                SlabOpening(
                    id=new_id(opening.id), host=host.id, x=p.x, y=p.y, xDim=width, yDim=height
                )
            )
        elif isinstance(host, WallElement) and p.x is not None and p.y is not None:
            wall_openings.append(
                WallOpening(
                    id=new_id(opening.id),
                    host=host.id,
                    offset=max(p.x - width / 2, 0.0),
                    sill=max(p.y - height / 2, 0.0),
                    width=width,
                    height=height,
                )
            )
    return slab_openings, wall_openings, notes


def with_mep_openings(building: BuildingModel, mep: MepModel) -> tuple[BuildingModel, list[str]]:
    """A copy of ``building`` with the openings of :func:`analysis_openings` added, to derive
    the analysis model from. The building model itself is left as it is."""
    slab_openings, wall_openings, notes = analysis_openings(building, mep)
    if not slab_openings and not wall_openings:
        return building, notes
    additions = building.additions.model_copy(
        update={
            "slabOpenings": [*building.additions.slabOpenings, *slab_openings],
            "wallOpenings": [*building.additions.wallOpenings, *wall_openings],
        }
    )
    notes.append(
        f"MEP: {len(slab_openings)} slab and {len(wall_openings)} wall openings from 07 MEP "
        "are cut into the analysis model"
    )
    return building.model_copy(update={"additions": additions}), notes
