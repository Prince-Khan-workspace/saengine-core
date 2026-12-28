"""The strength of footings and the soil pressure under them."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from saengine.design import rc


def _clip(
    u0: float, u1: float, v0: float, v1: float, a: float, gu: float, gv: float
) -> list[tuple[float, float]]:
    """The rectangle [u0, u1] x [v0, v1] cut to where ``a + gu u + gv v >= 0``: a convex polygon
    counter-clockwise (Sutherland-Hodgman against one half-plane)."""
    corners = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    values = [a + gu * u + gv * v for u, v in corners]
    polygon: list[tuple[float, float]] = []
    for k, (p, q) in enumerate(zip(corners, values, strict=True)):
        nxt, qn = corners[(k + 1) % 4], values[(k + 1) % 4]
        if q >= 0:
            polygon.append(p)
        if (q >= 0) != (qn >= 0):
            t = q / (q - qn)
            polygon.append((p[0] + t * (nxt[0] - p[0]), p[1] + t * (nxt[1] - p[1])))
    return polygon


def _polygon_moments(polygon: list[tuple[float, float]]) -> tuple[float, ...]:
    """∫1, ∫u, ∫v, ∫u², ∫uv, ∫v² over a simple counter-clockwise polygon (Green's theorem)."""
    area = su = sv = suu = suv = svv = 0.0
    count = len(polygon)
    if count < 3:
        return (0.0,) * 6
    for k in range(count):
        x0, y0 = polygon[k]
        x1, y1 = polygon[(k + 1) % count]
        cross = x0 * y1 - x1 * y0
        area += cross
        su += (x0 + x1) * cross
        sv += (y0 + y1) * cross
        suu += (x0 * x0 + x0 * x1 + x1 * x1) * cross
        svv += (y0 * y0 + y0 * y1 + y1 * y1) * cross
        suv += (x0 * y1 + 2 * x0 * y0 + 2 * x1 * y1 + x1 * y0) * cross
    return (area / 2, su / 6, sv / 6, suu / 12, suv / 24, svv / 12)


def _plane_integrals(
    a: float, gu: float, gv: float, clip: bool, u0: float, u1: float, v0: float, v1: float
) -> tuple[float, float, float]:
    """∫q, ∫q u, ∫q v over [u0, u1] x [v0, v1] for q = a + gu u + gv v (cut off at zero when
    ``clip``); exact. Computed about the rectangle's centre for accuracy."""
    if u1 <= u0 or v1 <= v0:
        return (0.0, 0.0, 0.0)
    uc, vc = (u0 + u1) / 2, (v0 + v1) / 2
    hu, hv = (u1 - u0) / 2, (v1 - v0) / 2
    local = a + gu * uc + gv * vc
    if clip:
        polygon = _clip(-hu, hu, -hv, hv, local, gu, gv)
    else:
        polygon = [(-hu, -hv), (hu, -hv), (hu, hv), (-hu, hv)]
    area, su, sv, suu, suv, svv = _polygon_moments(polygon)
    force = local * area + gu * su + gv * sv
    fu = local * su + gu * suu + gv * suv
    fv = local * sv + gu * suv + gv * svv
    return (force, fu + uc * force, fv + vc * force)


@dataclass(frozen=True)
class SoilPressure:
    """Soil pressure under a rectangular ``length`` (u) x ``width`` (v) base:
    ``q(u, v) = a + gu u + gv v`` [MPa, u and v in mm from the centroid], cut off at zero
    (``clip``) in partial contact."""

    total: float  # N, the resultant
    eu: float  # mm, eccentricity along u
    ev: float
    a: float
    gu: float
    gv: float
    clip: bool
    state: str  # "kern", "partial" (beyond the kern), "unstable" (outside the base), "uplift"
    qmax: float  # MPa
    qmin: float  # MPa (0 in partial contact)
    contact: float  # share of the base in contact (1 inside the kern)

    def at(self, u: float, v: float) -> float:
        q = self.a + self.gu * u + self.gv * v
        return max(q, 0.0) if self.clip else q

    def integrals(self, u0: float, u1: float, v0: float, v1: float) -> tuple[float, float, float]:
        """The force [N] on the rectangle [u0, u1] x [v0, v1] and its moments ∫q u, ∫q v."""
        return _plane_integrals(self.a, self.gu, self.gv, self.clip, u0, u1, v0, v1)

    def over(self, u0: float, u1: float, v0: float, v1: float) -> float:
        """The force [N] on the rectangle [u0, u1] x [v0, v1]."""
        return self.integrals(u0, u1, v0, v1)[0]


def _no_tension_plane(
    total: float, eu: float, ev: float, length: float, width: float
) -> tuple[float, float, float] | None:
    """The plane (a, gu, gv) of the no-tension contact pressure q = max(0, a + gu u + gv v) in
    equilibrium with ``total`` at (eu, ev): the minimum of the convex potential
    ½ ∫ max(0, q)² dA - (a, gu, gv)·(P, P eu, P ev), by Newton's method with backtracking. Its
    Hessian is the matrix of contact-area moments. None when it does not converge."""
    hu, hv = length / 2, width / 2
    target = np.array([total, total * eu, total * ev])
    scale = np.array([total, total * length, total * width])

    def matrix(x: np.ndarray) -> np.ndarray:
        area, su, sv, suu, suv, svv = _polygon_moments(_clip(-hu, hu, -hv, hv, *x))
        return np.array([[area, su, sv], [su, suu, suv], [sv, suv, svv]])

    def potential(x: np.ndarray, m: np.ndarray) -> float:
        return 0.5 * float(x @ m @ x) - float(x @ target)

    area = length * width
    x = np.array(
        [total / area, 12 * total * eu / (width * length**3), 12 * total * ev / (length * width**3)]
    )
    m = matrix(x)
    for _ in range(200):
        gradient = m @ x - target
        residual = float(np.max(np.abs(gradient) / scale))
        if residual < 1e-9:
            return float(x[0]), float(x[1]), float(x[2])
        try:
            step = np.linalg.solve(m, target) - x
        except np.linalg.LinAlgError:
            return None
        current, slope, lam = potential(x, m), float(gradient @ step), 1.0
        while lam > 1e-8:
            trial = x + lam * step
            m_trial = matrix(trial)
            if m_trial[0, 0] > 0 and potential(trial, m_trial) <= current + 1e-4 * lam * slope:
                break
            lam /= 2
        else:
            # No descent left within rounding: accept a solution already in equilibrium.
            return (float(x[0]), float(x[1]), float(x[2])) if residual < 1e-6 else None
        x, m = trial, m_trial
    return None


def soil_pressure(total: float, eu: float, ev: float, length: float, width: float) -> SoilPressure:
    """The pressure under a ``length`` (along u) x ``width`` base of a vertical resultant
    ``total`` [N] at ``(eu, ev)`` [mm] from the centroid."""
    if total <= 0:
        return SoilPressure(total, eu, ev, 0, 0, 0, False, "uplift", 0, 0, 0)
    area = length * width
    ru, rv = abs(eu) / length, abs(ev) / width
    mean = total / area
    linear = (
        mean,
        12 * total * eu / (width * length**3),
        12 * total * ev / (length * width**3),
    )
    corner_max, corner_min = mean * (1 + 6 * ru + 6 * rv), mean * (1 - 6 * ru - 6 * rv)
    if 6 * (ru + rv) <= 1 + 1e-9:
        return SoilPressure(total, eu, ev, *linear, False, "kern", corner_max, corner_min, 1.0)
    unstable = SoilPressure(total, eu, ev, *linear, False, "unstable", math.inf, -math.inf, 0)
    if ru >= 0.5 - 1e-9 or rv >= 0.5 - 1e-9:
        return unstable
    if min(ru, rv) < 1e-9:
        # One eccentricity: the triangular pressure in closed form.
        along_u = ru >= rv
        e, span, across = (eu, length, width) if along_u else (ev, width, length)
        rest = span / 2 - abs(e)
        qmax = 2 * total / (3 * across * rest)
        reach = 3 * rest
        sign = 1.0 if e > 0 else -1.0
        g = sign * qmax / reach
        a = qmax - g * sign * span / 2
        gu, gv = (g, 0.0) if along_u else (0.0, g)
        return SoilPressure(total, eu, ev, a, gu, gv, True, "partial", qmax, 0.0, reach / span)
    plane = _no_tension_plane(total, eu, ev, length, width)
    if plane is None:
        return unstable
    a, gu, gv = plane
    corners = [a + gu * su * length / 2 + gv * sv * width / 2 for su in (-1, 1) for sv in (-1, 1)]
    contact = _polygon_moments(_clip(-length / 2, length / 2, -width / 2, width / 2, *plane))[0]
    return SoilPressure(
        total, eu, ev, a, gu, gv, True, "partial", max(corners), 0.0, contact / area
    )


def size_factor(d: float) -> float:
    """λs = √(2 / (1 + 0.004 d)) <= 1 (ACI 22.5.5.1.3)."""
    return min(1.0, math.sqrt(2 / (1 + 0.004 * d)))


def one_way_shear_capacity(b: float, d: float, rho: float, fc: float, lam: float = 1.0) -> float:
    """φVc [N] of a footing strip without shear reinforcement: ACI 318-19 Table 22.5.5.1 (c),
    0.66 λs λ ρw^(1/3) √f'c b d, at most 0.42 λ √f'c b d (√f'c <= 8.3 MPa).

    Alpha 9 C8: with the pack's tabulated shear (IS 456 34.2.4.1, 40.2) Vc = τc b d, τc by
    100 ρ and the grade (no φ)."""
    from saengine.design import tabulated_shear

    if tabulated_shear.rules() is not None:
        return tabulated_shear.tau_c(fc, 100 * max(rho, 0.0), d=d) * b * d
    # Alpha 9 C5b: with the pack's variable strut method VRd,c of the strip (strut_shear).
    from saengine.design import method_selection

    if method_selection.uses("shear", "variableStrut"):
        from saengine.design import strut_shear

        return strut_shear.concrete_resistance(b, d, max(rho, 0.0), fc)
    root = min(math.sqrt(fc), 8.3)
    vc = 0.66 * size_factor(d) * lam * max(rho, 0.0) ** (1 / 3) * root * b * d
    return rc.value("PHI_SHEAR") * min(vc, 0.42 * lam * root * b * d)


def punching_stress(
    c1: float, c2: float, d: float, b0: float, alpha_s: float, fc: float, lam: float = 1.0
) -> float:
    """vc [MPa] of two-way shear without shear reinforcement (ACI 318-19 Table 22.6.5.2): the
    least of 0.33, 0.17 (1 + 2/β) and 0.083 (2 + αs d / b0) times λs λ √f'c, β the long over
    the short side of the column.

    Alpha 9 C8: with the pack's ``rootStress`` punching (IS 456 31.6.3), ks τc divided by the
    pack's φ for shear, so that the callers' φ vc is ks τc (no φ in that method)."""
    from saengine.design import tabulated_shear

    if tabulated_shear.punching_rules() is not None:
        # Alpha 9 C20b: d, b0 and αs for the tensile form (GB 50010 6.5.1 type; root ignores).
        allowed = tabulated_shear.punching_stress(fc, min(c1, c2), max(c1, c2), d, b0, alpha_s)
        return allowed / rc.value("PHI_SHEAR")
    root = min(math.sqrt(fc), 8.3)
    beta = max(c1, c2) / min(c1, c2)
    factor = min(0.33, 0.17 * (1 + 2 / beta), 0.083 * (2 + alpha_s * d / b0))
    return factor * size_factor(d) * lam * root


def min_steel_ratio(fy: float) -> float:
    """As,min / Ag of a slab or footing with deformed bars (ACI 318-19 Table 7.6.1.1); alpha 9
    C8: the pack's slab ratio where it gives ``memberLimits`` (IS 456 26.5.2.1, 34.5.2)."""
    from saengine.design.member_limits import limits

    found = limits()
    if found is not None:
        return found.slabMin[1] if fy <= found.plainFy else found.slabMin[0]
    if fy < 420:
        return 0.0020
    return max(0.0018 * 420 / fy, 0.0014)


def plain_flexure(h: float, fc: float, lam: float = 1.0) -> float:
    """φMn [N·mm per metre] of plain concrete in flexure: 0.60 x 0.42 λ √f'c Sm (ACI 318-19
    14.5.2.1 (a), φ per 21.2.1), with h less 50 mm for a footing cast against soil
    (14.5.1.7)."""
    depth = max(h - 50.0, 0.0)
    return 0.60 * 0.42 * lam * math.sqrt(fc) * 1000 * depth**2 / 6
