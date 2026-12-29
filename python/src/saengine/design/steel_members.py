"""The structural steel members of the building model, a designed simple connection and the geometry
of a brace's gusset, as the steel sheets draw them and the fabrication model cuts them.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

Point = tuple[float, float]
Point3 = tuple[float, float, float]
KINDS = ("beam", "column", "brace")
GUSSET_CLEARANCE = 50.0
"""mm a brace tab's corner keeps from the frame member the gusset is welded to (drafting)."""
BRACE_SETBACK = 50.0
"""mm from the gusset's free end to the brace's end (drafting: room to erect and weld)."""


def natural_key(text: str) -> tuple[Any, ...]:
    """``M2`` before ``M10``."""
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text))


@dataclass
class SteelMember:
    """A structural steel beam, column or brace between two points in space (mm), with its
    section and its mass as the bill of quantities measures it (``mass`` None: not in it)."""

    id: str
    mark: str
    kind: str  # beam | column | brace
    section: str  # "SHS 150x150x8", "W310x39", ...
    shape: str  # the 04 Objects profile shape (I, U, L, rectangleHollow, circleHollow, ...)
    depth: float  # mm, in the member's elevation (across its axis)
    width: float  # mm, in plan
    start: Point3
    end: Point3
    grade: str = ""  # the material's grade ("ASTM A572 Grade 50")
    material: str = ""  # the 03 Materials id
    mass: float | None = None  # kg, the BOQ's
    connection: str = ""  # the connection mark at both ends ("CN1"), "" none

    @property
    def length(self) -> float:
        return math.dist(self.start, self.end)

    @property
    def mass_per_metre(self) -> float | None:
        """kg/m as the BOQ's mass over the centreline length (the BOQ measures it so)."""
        if self.mass is None or self.length <= 0:
            return None
        return self.mass / (self.length / 1000)


@dataclass
class SteelConnectionDetail:
    """A designed simple connection (:mod:`saengine.design.steel_connections`) as drawn: the
    connection of an object type (``data``: its 04 Objects JSON), the member section it
    connects, where it is used and what the design checks found."""

    mark: str
    kind: str  # finPlate | endPlate | gusset
    data: dict[str, Any]
    section: str
    shape: str
    depth: float  # mm, the member's depth (a brace: across the axis in its elevation)
    width: float
    web: float  # mm, web (hollow: wall) thickness
    flange: float  # mm
    members: list[str] = field(default_factory=list)
    plate_grade: str = ""
    angle: float = 45.0  # a brace's slope from the horizontal [degrees]
    whitmore: float | None = None  # mm, the Whitmore width the design checks
    utilisation: float | None = None
    ok: bool | None = None

    @property
    def ends(self) -> int:
        return 2 * len(self.members)

    @property
    def bolts(self) -> int:
        """Bolts at one end."""
        lines = int(self.data.get("lines", 2 if self.kind == "endPlate" else 1))
        return int(self.data.get("rows", 1)) * lines


def joist_label(joist: Any) -> str:
    """How the drawings and the bills name an open-web joist: as the bill of quantities names
    it (:mod:`saengine.boq.quantities`), its designation, else its depth."""
    if getattr(joist, "designation", None):
        return str(joist.designation)
    if getattr(joist, "kind", "joist") == "joistGirder":
        return f"joist girder {float(joist.depth):g} mm deep"
    return f"open-web joist {float(joist.depth):g} mm deep"


def _is_steel(material: Any) -> bool:
    from saengine.library.materials import Category

    return material is not None and material.category == Category.STEEL


def _section(profile: Any) -> tuple[str, str, float, float, float, float]:
    """name, shape, depth, width, web, flange of a steel profile (the section table's)."""
    from saengine.library.steel_sections import section_of_profile

    try:
        s = section_of_profile(profile)
    except (TypeError, ValueError, KeyError, AttributeError):
        p = profile.model_dump() if hasattr(profile, "model_dump") else dict(profile)
        h = float(p.get("yDim") or p.get("overallDepth") or p.get("depth") or 200)
        b = float(p.get("xDim") or p.get("overallWidth") or p.get("flangeWidth") or h)
        t = float(p.get("wallThickness") or p.get("webThickness") or 8)
        return f"{p.get('shape', 'section')} {h:g}x{b:g}", str(p.get("shape", "")), h, b, t, t
    name = s.name
    if name == "custom":
        name = f"{s.family} {s.h:g}x{s.b:g}x{s.tw:g}" if s.tw else f"{s.family} {s.h:g}x{s.b:g}"
    return name, s.shape, s.h, s.b, s.tw, s.tf


def steel_members(bim: Any, objects: Any, materials: Any) -> list[SteelMember]:
    """The structural steel members of the building model (beams, columns, braces)."""
    if materials is None:
        return []
    types = {o.id: o for o in objects.objects}
    out: list[SteelMember] = []

    def add(member_id: str, type_id: str, start, end) -> None:
        t = types.get(type_id)
        if t is None or t.kind not in KINDS or getattr(t, "profile", None) is None:
            return
        material = materials.get(t.material)
        if not _is_steel(material):
            return
        name, shape, h, b, _, _ = _section(t.profile)
        joist = getattr(t, "joist", None)
        if joist is not None:
            # an open-web joist: its designation and depth, not its analysis profile
            name, h = joist_label(joist), float(joist.depth)
        grade = material.steel.grade if material.steel is not None else material.name
        out.append(
            SteelMember(
                member_id,
                member_id,
                t.kind,
                name,
                shape,
                h,
                b,
                tuple(float(v) for v in start),  # type: ignore[arg-type]
                tuple(float(v) for v in end),  # type: ignore[arg-type]
                grade,
                material.id,
            )
        )

    for e in bim.elements:
        if e.kind == "column":
            add(e.id, e.type, (*e.position, e.bottom), (*e.position, e.top))
        elif e.kind == "beam":
            add(e.id, e.type, (*e.start, e.elevation), (*e.end, e.elevation))
        elif e.kind == "member":
            add(e.id, e.type, e.start, e.end)
    for m in bim.additions.members:
        add(m.id, m.type, (m.x1, m.y1, m.z1), (m.x2, m.y2, m.z2))
    out.sort(key=lambda m: (KINDS.index(m.kind), natural_key(m.mark)))
    return out


def _ceil(value: float, step: float = 5.0) -> float:
    return math.ceil(value / step - 1e-9) * step


class GussetGeometry:
    """A bolted brace end on a gusset welded to a frame member, in the detail's coordinates
    (mm): the weld along y = 0 centred on x = 0, the brace axis through the origin at
    ``angle`` from the horizontal; ``s`` along the axis, ``t`` across it."""

    def __init__(self, c: SteelConnectionDetail) -> None:
        from shapely.geometry import MultiPoint, box

        d = c.data
        self.rows = int(d.get("rows", 3))
        self.lines = int(d.get("lines", 2))
        self.pitch = float(d.get("pitch", 70))
        self.gauge = float(d.get("gauge", 60))
        self.end = float(d.get("endDistance", 35))
        self.edge = float(d.get("edgeDistance", 35))
        self.weld = float(d.get("gussetWeldLength", 300))
        self.tab_weld = float(d.get("tabWeldLength", 150))
        self.angle = min(max(c.angle or 45.0, 25.0), 65.0)
        a = math.radians(self.angle)
        self.u = (math.cos(a), math.sin(a))
        self.v = (-math.sin(a), math.cos(a))
        spread = (self.lines - 1) * self.gauge / 2
        self.half_tab = spread + self.edge
        self.tab_end = _ceil((GUSSET_CLEARANCE + self.half_tab * math.cos(a)) / math.sin(a))
        self.first = self.tab_end + self.end
        self.last = self.first + (self.rows - 1) * self.pitch
        self.free_end = self.last + self.end
        self.brace_end = self.free_end + BRACE_SETBACK
        self.whitmore = c.whitmore or (2 * spread + 2 * (self.rows - 1) * self.pitch * math.tan(
            math.radians(30)))  # fmt: skip
        half = _ceil(max(self.whitmore / 2, self.half_tab) + 15)
        self.half_width = half
        hull = MultiPoint(
            [(-self.weld / 2, 0), (self.weld / 2, 0), self.at(self.tab_end, half),
             self.at(self.tab_end, -half), self.at(self.free_end, half),
             self.at(self.free_end, -half)]
        ).convex_hull  # fmt: skip
        hull = hull.intersection(box(-1e6, 0, 1e6, 1e6))
        self.gusset = [(float(x), float(y)) for x, y in list(hull.exterior.coords)[:-1]]
        xs = [x for x, _ in self.gusset]
        self.frame = (min(*xs, -self.weld / 2) - 60, max(*xs, self.weld / 2) + 60)
        """The frame member drawn under the gusset: from x to x."""
        self.far = self.brace_end + self.tab_weld + 100
        """Where the brace drawn is broken off (along the axis)."""
        self.bolts = [
            (self.first + i * self.pitch, -spread + j * self.gauge)
            for i in range(self.rows)
            for j in range(self.lines)
        ]

    def at(self, s: float, t: float) -> Point:
        return (s * self.u[0] + t * self.v[0], s * self.u[1] + t * self.v[1])
