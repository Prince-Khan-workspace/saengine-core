"""Where the bars of a beam and column joint pass each other, and their cranks."""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

#: Joint: beams within this of the column top are framing into it [mm].
LEVEL_TOL = 60.0


#: Beam bars cranked at a joint go 1 across in this many along (practice for offset bars).
CRANK_SLOPE = 6.0


#: Offsets smaller than this are not cranked [mm].
CRANK_MIN = 1.0


@dataclass
class Limits:
    """The least clear spacings of the code pack (``detailing.spacing``)."""

    layer_min: float
    layer_db: float
    between_layers: float
    column_min: float
    column_db: float

    def layer(self, db: float) -> float:
        return max(self.layer_min, self.layer_db * db)

    def column(self, db: float) -> float:
        return max(self.column_min, self.column_db * db)


def limits() -> Limits | None:
    """The limits of the active code pack, or None when it gives none."""
    from saengine.codes import context as code_context

    spacing = getattr(code_context.table("detailing"), "spacing", None)
    if spacing is None:
        return None
    return Limits(
        float(spacing.layerMin),
        float(spacing.layerDb),
        float(spacing.betweenLayers),
        float(spacing.columnMin),
        float(spacing.columnDb),
    )


@dataclass
class Slot:
    """A bar position of the section: ``x`` across, ``y`` up from the centre [mm]."""

    x: float
    y: float
    dia: float
    face: str  # top | bottom | side | perimeter
    taken: list[tuple[float, float, float]] = field(default_factory=list)  # from, to, lap
    shift: dict[str, float] = field(default_factory=dict)  # across offset at a joint (column)

    def free(self, a: float, b: float, lap: float) -> bool:
        for t0, t1, other in self.taken:
            overlap = min(b, t1) - max(a, t0)
            if overlap > max(lap, other) + 1.0:
                return False
        return True


def _section(type_: Any, materials: dict[str, Any]) -> Any:
    from saengine.design.rc import section_of

    concrete = materials.get(getattr(type_, "material", ""))
    aggregate = getattr(getattr(concrete, "concrete", None), "maxAggregate", None)
    return section_of(type_.profile, type_.reinforcement, 1.0, 1.0, aggregate=aggregate)


def beam_slots(section: Any, side_count: int) -> list[Slot]:
    """The section's bars as slots of a beam, with their face: the ``side_count`` bars nearest
    mid-depth on the outer verticals are side bars."""
    bars = list(section.bars)
    by_mid = sorted(range(len(bars)), key=lambda i: abs(bars[i].y))
    sides = set(by_mid[:side_count]) if side_count else set()
    slots = []
    for i, bar in enumerate(bars):
        face = "side" if i in sides else ("top" if bar.y > 0 else "bottom")
        slots.append(Slot(bar.x, bar.y, bar.dia, face))
    return _corner_first(slots)


def column_slots(section: Any) -> list[Slot]:
    return _corner_first([Slot(b.x, b.y, b.dia, "perimeter") for b in section.bars])


def _corner_first(slots: list[Slot]) -> list[Slot]:
    """Outer rows first, then the bars furthest from the centre line (the corners)."""
    return sorted(slots, key=lambda s: (-abs(s.y), -abs(s.x)))


def _assign(slots: list[Slot], face: str | None, dia: float, a: float, b: float, lap: float):
    """A free slot of ``face`` (None: any) for a bar of ``dia`` from ``a`` to ``b``; the matching
    diameter first, then any; None when none is free."""
    pool = [s for s in slots if face is None or s.face == face]
    for exact in (True, False):
        for slot in pool:
            if exact and abs(slot.dia - dia) > 0.5:
                continue
            if slot.free(a, b, lap):
                slot.taken.append((a, b, lap))
                return slot
    return None


def _beam_layout(
    element: dict[str, Any], type_: Any, materials: dict[str, Any]
) -> tuple[list[Slot], list[tuple[dict[str, Any], list[Slot | None]]]]:
    """The section positions of a beam line and the positions its longitudinal bars take: the
    ones the detailing model kept (``at.slots``, see :func:`joint_cranks`), else the longest
    runs first, corners first (:func:`_assign`)."""
    sides = sum(g.count for g in type_.reinforcement.longitudinal if g.position == "sides")
    slots = beam_slots(_section(type_, materials), sides)
    longitudinal = [
        bar for bar in element.get("bars") or [] if bar.get("role") in ("top", "bottom", "side")
    ]
    longitudinal.sort(key=lambda bar: -(bar["at"]["to"] - bar["at"]["from"]))
    placed: list[tuple[dict[str, Any], list[Slot | None]]] = []
    for bar in longitudinal:
        a, c = float(bar["at"]["from"]), float(bar["at"]["to"])
        face = bar["at"].get("face", bar["role"])
        lap = float(bar.get("lap") or 0.0)
        kept = bar["at"].get("slots") or []
        taken: list[Slot | None] = []
        for k in range(int(bar.get("count") or 0)):
            if k < len(kept):
                x, y = kept[k]
                slot = next((s for s in slots if abs(s.x - x) < 0.5 and abs(s.y - y) < 0.5), None)
                if slot is not None:
                    slot.taken.append((a, c, lap))
            else:
                slot = _assign(slots, face, float(bar["dia"]), a, c, lap)
            taken.append(slot)
        placed.append((bar, taken))
    return slots, placed


def _path(
    a: float, c: float, x: float, cranks: Sequence[dict[str, Any]]
) -> list[tuple[float, float]]:
    """The plan path ``(along, across)`` of a beam bar from ``a`` to ``c`` at the section
    position ``x``: offset by each crank's ``offset`` over its ``from``-``to`` (a joint), going
    over at 1 in ``CRANK_SLOPE`` outside it."""
    points: list[tuple[float, float]] = []
    for crank in sorted(cranks, key=lambda k: float(k["from"])):
        dx = float(crank["offset"])
        run = CRANK_SLOPE * abs(dx)
        lo, hi = float(crank["from"]), float(crank["to"])
        if points and lo - run < points[-1][0]:  # the joints are too close: straight across
            points.pop()
            points += [(lo, x + dx), (hi, x + dx), (hi + run, x)]
        else:
            points += [(lo - run, x), (lo, x + dx), (hi, x + dx), (hi + run, x)]
    if not points:
        return [(a, x), (c, x)]

    def across(s: float) -> float:
        if s <= points[0][0]:
            return points[0][1]
        for (s0, x0), (s1, x1) in itertools.pairwise(points):
            if s0 <= s <= s1:
                return x0 if s1 - s0 < 1e-9 else x0 + (x1 - x0) * (s - s0) / (s1 - s0)
        return points[-1][1]

    path = [(a, across(a)), *((s, v) for s, v in points if a + 1e-6 < s < c - 1e-6)]
    path.append((c, across(c)))
    return [p for i, p in enumerate(path) if i == 0 or p != path[i - 1]]


def path_extra(a: float, c: float, cranks: Sequence[dict[str, Any]]) -> float:
    """How much longer than ``c - a`` the cranked path of a bar is [mm]."""
    path = _path(a, c, 0.0, cranks)
    return sum(math.hypot(s1 - s0, x1 - x0) for (s0, x0), (s1, x1) in itertools.pairwise(path)) - (
        path[-1][0] - path[0][0]
    )


def _framing(
    element: dict[str, Any], beams: list[dict[str, Any]], out: dict
) -> Iterable[tuple[dict[str, Any], tuple, float, float]]:
    """The beams framing into the top of column ``element``: (beam, its geometry in
    ``out["slots"]``, the joint's centre along the beam, half its width along the beam)."""
    column = out["columns"].get(element["id"])
    if column is None:
        return
    top = column[4]
    for beam in beams:
        geometry = out["slots"].get(beam["id"])
        if geometry is None or abs(float(beam["at"]["elevation"]) - top) > LEVEL_TOL:
            continue
        support = next(
            (s for s in beam["at"].get("supports") or [] if s.get("ref") == element["id"]), None
        )
        if support is not None:
            yield beam, geometry, float(support["s"]), float(support.get("width") or 0.0) / 2


def _through(slots: list[Slot], s0: float, half: float) -> list[Slot]:
    """The top and bottom positions of a beam with a bar passing the joint ``s0`` ± ``half``."""
    return [
        slot
        for slot in slots
        if slot.face in ("top", "bottom")
        and any(a - 1 <= s0 + half and b + 1 >= s0 - half for a, b, _ in slot.taken)
    ]


def _free(w: float, blocked: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The closed intervals of [-w, w] outside the open ``blocked`` intervals."""
    free, start = [], -w
    for lo, hi in sorted(blocked):
        if lo > w:
            break
        if lo > start:
            free.append((start, lo))
        start = max(start, hi)
    if start <= w:
        free.append((start, w))
    return free


def _attempt(xs: list[float], db: float, cols: list[tuple[float, float]], w: float,
             lim: Limits, t: float) -> list[float] | None:  # fmt: skip
    """``xs`` (sorted) moved as little as they need to stay ``t`` times the pack's clear
    spacing from the column bars ``cols`` (across position, diameter) and from each other,
    within ±``w``; None when they do not fit."""
    eps = 1e-6
    sp = db + t * lim.layer(db)
    blocked = [
        (xc - h, xc + h) for xc, dc in cols for h in ((db + dc) / 2 + t * lim.layer(max(db, dc)),)
    ]
    free = _free(w, blocked)

    def after(v: float) -> float | None:
        return next((max(v, lo) for lo, hi in free if hi >= v - eps), None)

    def before(v: float) -> float | None:
        return next((min(v, hi) for lo, hi in reversed(free) if lo <= v + eps), None)

    n = len(xs)
    least: list[float] = []
    for j in range(n):
        v = after(-w if j == 0 else least[-1] + sp)
        if v is None or v > w + eps:
            return None
        least.append(v)
    most = [0.0] * n
    for j in reversed(range(n)):
        v = before(w if j == n - 1 else most[j + 1] - sp)
        if v is None or v < least[j] - eps:
            return None
        most[j] = v
    placed: list[float] = []
    for j, x in enumerate(xs):
        lo = least[j] if j == 0 else max(least[j], placed[-1] + sp)
        hi = most[j]
        best = None
        for a, b in free:  # the free point nearest the bar's own position
            a, b = max(a, lo), min(b, hi)
            if b < a - eps:
                continue
            v = min(max(x, a), b)
            if best is None or abs(v - x) < abs(best - x) - eps:
                best = v
        if best is None:
            return None
        placed.append(best)
    return placed


def place_through(
    xs: list[float], db: float, cols: list[tuple[float, float]], w: float, lim: Limits
) -> list[float] | None:
    """Across positions for the bars ``xs`` of a beam layer passing a joint, clear of the column
    bars ``cols`` (across position, diameter) by the pack's clear spacing (8.1.6.1 in the default
    pack, taken for crossing bars) and of each other, never further out than ±``w`` (the
    beam's outer bars: they only move inward). Where that does not fit, the largest share of
    that spacing that does (the check reports them tight); None when they cannot pass at all.
    The bars keep their order and move as little as they can (unmoved when already clear)."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    sorted_xs = [xs[i] for i in order]
    found = _attempt(sorted_xs, db, cols, w, lim, 1.0)
    if found is None:
        low = _attempt(sorted_xs, db, cols, w, lim, 0.0)
        if low is None:
            return None
        lo_t, hi_t = 0.0, 1.0
        for _ in range(30):
            mid = (lo_t + hi_t) / 2
            trial = _attempt(sorted_xs, db, cols, w, lim, mid)
            if trial is None:
                hi_t = mid
            else:
                lo_t, low = mid, trial
        found = low
    out = [0.0] * len(xs)
    for i, x in zip(order, found, strict=True):
        out[i] = x
    return out


def _cranks_at(element: dict[str, Any], beams: list[dict[str, Any]], out: dict, lim: Limits):
    """Sets ``shift[column]`` on the positions of the beams framing into the top of column
    ``element`` whose bars must move to pass its bars (:func:`place_through`); returns
    ``{beam id: (from, to)}``, the joint along each beam."""
    slots_c, (px, py), (cr, sr), _, _ = out["columns"][element["id"]]
    col_points = [(px + s.x * cr - s.y * sr, py + s.x * sr + s.y * cr, s.dia) for s in slots_c]
    zones: dict[str, tuple[float, float]] = {}
    for beam, geometry, s0, half in _framing(element, beams, out):
        slots_b, (ox, oy), (ux, uy), *_ = geometry
        nx, ny = -uy, ux
        zones[beam["id"]] = (s0 - half, s0 + half)
        rows: dict[tuple[str, int], list[Slot]] = {}
        for slot in _through(slots_b, s0, half):
            rows.setdefault((slot.face, round(slot.y)), []).append(slot)
        for (face, y), row in rows.items():
            # within the beam's outer bars on that face (a second layer may spread as wide)
            w = max(abs(s.x) for s in slots_b if s.face == face)
            db = max(s.dia for s in row)
            cols = [((cx - ox) * nx + (cy - oy) * ny, dc) for cx, cy, dc in col_points]
            moved = place_through([s.x for s in row], db, cols, w, lim)
            if moved is None:
                continue
            for slot, x in zip(row, moved, strict=True):
                if abs(x - slot.x) >= CRANK_MIN:
                    slot.shift[element["id"]] = round(x - slot.x, 1)
    return zones


def joint_cranks(elements: list[dict[str, Any]], types: dict[str, Any], materials: Any) -> None:
    """Beam bars through the column bars (in place, before the marks are given): at each
    beam-column joint the bars of each beam layer that would cross a column bar closer than the
    pack's clear spacing (a beam flush with the column face: its corner bars on the column's
    bar line) are cranked across to pass inside the column cage, as detailers do
    (:func:`place_through`), at 1 in ``CRANK_SLOPE`` outside the joint. A bar entry of the
    detailing model whose bars crank becomes entries of the bars alike: the cranked ones keep
    their shape and dimensions, with ``crank`` the length the cranks add (in ``length``; the
    BBS adds it to the shape's cutting length) and a remark, the cranks in
    ``at.cranks`` (per bar: ``{"at", "from", "to", "offset"}``) and every bar's section position
    in ``at.slots``, so the cages draw what is scheduled. Nothing changes without the pack's
    spacing limits."""
    lim = limits()
    if lim is None:
        return
    mats = {m.id: m for m in (materials.materials if materials is not None else [])}
    out: dict[str, Any] = {"slots": {}, "columns": {}}
    layouts: dict[str, list[tuple[dict[str, Any], list[Slot | None]]]] = {}
    beams = []
    for element in elements:
        kind, type_ = element.get("kind"), types.get(element.get("type"))
        if kind not in ("beam", "column") or not element.get("bars") or element.get("precast"):
            continue  # a precast piece's bars stay in the piece (W4C-16)
        if type_ is None or getattr(type_, "reinforcement", None) is None:
            continue
        at = element.get("at") or {}
        try:
            if kind == "beam":
                slots, placed = _beam_layout(element, type_, mats)
                out["slots"][element["id"]] = (
                    slots, tuple(at["origin"]), tuple(at["direction"]), float(at["elevation"]),
                    float(at["depth"]), float(at["width"]), float(at.get("topDrop") or 0.0),
                    float(at.get("bottomRise") or 0.0),
                )  # fmt: skip
                layouts[element["id"]] = placed
                beams.append(element)
            else:
                rot = math.radians(float(at.get("rotation") or 0.0))
                out["columns"][element["id"]] = (
                    column_slots(_section(type_, mats)), tuple(at["position"]),
                    (math.cos(rot), math.sin(rot)), float(at["bottom"]), float(at["top"]),
                )  # fmt: skip
        except (KeyError, TypeError, ValueError, AttributeError):
            continue  # not laid out: drawn (or noted) by the cages as before
    zones: dict[str, dict[str, tuple[float, float]]] = {}
    for element in elements:
        if element.get("id") in out["columns"]:
            for beam_id, zone in _cranks_at(element, beams, out, lim).items():
                zones.setdefault(beam_id, {})[element["id"]] = zone
    for beam in beams:
        _split_cranked(beam, layouts[beam["id"]], zones.get(beam["id"]) or {})


def _split_cranked(
    beam: dict[str, Any],
    placed: list[tuple[dict[str, Any], list[Slot | None]]],
    zones: dict[str, tuple[float, float]],
) -> None:
    """The bar entries of ``beam`` split by their cranks (see :func:`joint_cranks`)."""
    cranked_at: set[str] = set()
    for bar, taken in placed:
        a, c = float(bar["at"]["from"]), float(bar["at"]["to"])
        groups: dict[float, list[tuple[Slot | None, list[dict[str, Any]]]]] = {}
        for slot in taken:
            cranks = []
            for ref, dx in sorted((slot.shift if slot is not None else {}).items()):
                lo, hi = zones.get(ref, (0.0, 0.0))
                if ref in zones and a - 1 <= hi and c + 1 >= lo:
                    cranks.append({"at": ref, "from": round(lo, 1), "to": round(hi, 1),
                                   "offset": dx})  # fmt: skip
            # the length the cranks add, up to the whole mm (bars within a mm share a mark)
            extra = float(math.ceil(path_extra(a, c, cranks) - 1e-6)) if cranks else 0.0
            groups.setdefault(extra, []).append((slot, cranks))
        plain = groups.pop(0.0, [])
        entries = []
        for extra, members in sorted(groups.items()):
            entry = {**bar, "at": dict(bar["at"])}
            entry["count"] = len(members)
            entry["length"] = round(float(bar.get("length") or 0.0) + extra, 1)
            entry["crank"] = extra  # the BBS adds it to the shape's cutting length
            refs = sorted({k["at"] for _, cranks in members for k in cranks})
            most = max(abs(k["offset"]) for _, cranks in members for k in cranks)
            # short (the BBS sheets wrap it); the beam's note says why
            remark = f"cranked {most:.0f} at {', '.join(refs)}"
            entry["remarks"] = f"{bar['remarks']}; {remark}" if bar.get("remarks") else remark
            entry["at"]["slots"] = [[s.x, s.y] for s, _ in members if s is not None]
            entry["at"]["cranks"] = [cranks for _, cranks in members]
            entries.append(entry)
            cranked_at.update(refs)
        if not entries:
            bar["at"]["slots"] = [[s.x, s.y] for s, _ in plain if s is not None]
            continue
        # the first group keeps the entry itself (the laps refer to it), the others follow it
        if plain:
            bar["count"] = len(plain)
            bar["at"]["slots"] = [[s.x, s.y] for s, _ in plain if s is not None]
            bar["at"].pop("cranks", None)
        else:
            first = entries.pop(0)
            bar.clear()
            bar.update(first)
        index = next(i for i, b in enumerate(beam["bars"]) if b is bar)
        beam["bars"][index + 1 : index + 1] = entries
        for lap in beam.get("laps") or []:
            if any(b is bar for b in lap.get("bars") or []):
                lap["bars"] += entries
    if cranked_at:
        beam["notes"].append(
            f"bars cranked at {', '.join(sorted(cranked_at))} to pass inside the column bars, 1 in "
            f"{CRANK_SLOPE:g} outside the joint (practice; the clear spacing of the code pack "
            "taken for crossing bars); their marks are scheduled with the cranks' length"
        )
