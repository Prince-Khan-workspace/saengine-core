"""The basics of the analysis model every program reads the same way: its stamp, the elements' axes and the pinned member ends."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from typing import Any

import numpy as np

#: The equation solver of every analysis case. Rigid diaphragms tie each floor's master node to
#: all of that floor's shell nodes, so a banded solver's band spans the floor: BandGeneral needed
#: gigabytes (and failed) on a 10-storey flat plate at the 500 mm mesh, where the sparse UmfPack
#: solves it in seconds with the same displacements.
SOLVER = "UmfPack"


def quarter_turns(rotation: float) -> int | None:
    """Quarter turns of a column's ``rotation`` [°] when it is a multiple of 90°, else None
    (the column is then analysed at its own angle, :func:`column_vecxz`)."""
    turns = round(rotation / 90)
    return turns if abs(rotation - 90 * turns) <= 1e-6 else None


def analysed_turns(rotation: float, exact: bool) -> int:
    """The quarter turns by which the analysis swaps a column's section: with ``exact``
    (``analysis.exactColumnRotation``) only a multiple of 90° swaps it (any other angle turns
    the element's axes instead, :func:`column_vecxz`: 0 turns); without it the angle rounded to
    quarter turns, as before. The design and slenderness must use the same rule:
    ``analysed_turns(rotation, exact) % 2 == 1`` is a column whose axes are swapped."""
    turns = quarter_turns(rotation)
    if exact:
        return turns or 0
    return round(rotation / 90)


def stamp(text: str) -> str:
    return hashlib.sha1(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _js_number(value: float) -> str:
    """``value`` as JavaScript's ``JSON.stringify`` writes it (shortest round trip)."""
    if not math.isfinite(value):
        return "null"
    if value == int(value) and abs(value) < 1e21:
        return str(int(value))
    from decimal import Decimal

    sign, digits, exponent = Decimal(repr(value)).as_tuple()
    text = "".join(map(str, digits)).rstrip("0")
    exponent = int(exponent) + len(digits) - len(text)
    k, n = len(text), len(text) + exponent  # value = 0.text × 10^n
    if k <= n <= 21:
        out = text + "0" * (n - k)
    elif 0 < n <= 21:
        out = f"{text[:n]}.{text[n:]}"
    elif -6 < n <= 0:
        out = "0." + "0" * -n + text
    else:
        e = n - 1
        out = (text if k == 1 else f"{text[0]}.{text[1:]}") + f"e{'+' if e >= 0 else '-'}{abs(e)}"
    return ("-" if sign else "") + out


def js_json(value: Any) -> str:
    """``value`` (parsed JSON) as JavaScript's ``JSON.stringify(value)`` writes it, so a stamp of
    it matches the workbench's (``mepModelStamp`` in partSources.ts)."""
    import json

    if value is None or value is True or value is False:
        return json.dumps(value)
    if isinstance(value, int):
        return str(value) if abs(value) <= 2**53 else _js_number(float(value))
    if isinstance(value, float):
        return _js_number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list | tuple):
        return "[" + ",".join(js_json(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{js_json(str(k))}:{js_json(v)}" for k, v in value.items()) + "}"
    raise TypeError(f"not JSON: {type(value).__name__}")


#: Keys of ``02 Project Settings/project-settings.json`` the analysis model does not take: the
#: project's details and the drawings' title block (the model's name is only a label).
SETTINGS_INFO_KEYS = ("project", "drawings")


#: Keys of the settings' ``foundation`` section the analysis model does not take (N-X9): the
#: allowable bearing sizes the footings only.
SETTINGS_FOUNDATION_DESIGN_KEYS = ("allowableBearing",)


def settings_stamp(
    text: str, legacy: bool = False, code_tables: frozenset[str] | set[str] | None = None
) -> str:
    """The stamp an analysis model records for the project settings (key ``settings``): of the
    settings without :data:`SETTINGS_INFO_KEYS` and the foundation's design-only keys
    (:data:`SETTINGS_FOUNDATION_DESIGN_KEYS`), so typing the engineer's name, a revision or the
    qa leaves the model current. ``legacy``: the stamp of models derived before the qa was left
    out. ``code_tables``: the code pack tables the derivation read; the project's overrides of
    other tables (``codeOverrides``, a ramp slope, φ) are left out, the analysis does not read
    them (B10-32 of usability walk 3). The workbench computes the same (``femSettingsStamp`` in
    partSources.ts); a text that is not a JSON object is stamped whole."""
    import json

    try:
        document = json.loads(text)
    except ValueError:
        return stamp(text)
    if not isinstance(document, dict):
        return stamp(text)
    kept = {k: v for k, v in document.items() if k not in SETTINGS_INFO_KEYS}
    if not legacy and isinstance(kept.get("foundation"), dict):
        kept["foundation"] = {
            k: v for k, v in kept["foundation"].items() if k not in SETTINGS_FOUNDATION_DESIGN_KEYS
        }
    if code_tables is not None and isinstance(kept.get("codeOverrides"), dict):
        from saengine.codes.overrides import restricted

        overrides = restricted(kept["codeOverrides"], code_tables)
        if overrides:
            kept["codeOverrides"] = overrides
        else:
            del kept["codeOverrides"]
    return stamp(js_json(kept))


#: The stamps worked out last, by a hash of the model's raw text (a 10-storey model takes
#: seconds to stamp, and Run All's steps stamp the same file many times).
_MODEL_STAMPS: dict[bytes, str] = {}


def model_stamp(data: bytes | str) -> str:
    """The stamp of an analysis model's text without its ``meta`` (its name and the stamps of
    the sources it was derived from): what the solver computes from, so a model derived again
    to the same analysis keeps its results and the runs made from them (Run All's kept
    analysis, the design checks' cache, the response spectrum design). The workbench computes
    the same (``femModelStamp`` in runAll.ts); a text that is not a JSON object is stamped
    whole."""
    import hashlib
    import json

    raw = data if isinstance(data, bytes) else data.encode("utf-8", errors="surrogatepass")
    key = hashlib.sha1(raw).digest()
    found = _MODEL_STAMPS.get(key)
    if found is not None:
        return found
    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    try:
        document = json.loads(text)
    except ValueError:
        result = stamp(text)
    else:
        result = (
            stamp(js_json({k: v for k, v in document.items() if k != "meta"}))
            if isinstance(document, dict)
            else stamp(text)
        )
    if len(_MODEL_STAMPS) >= 8:
        _MODEL_STAMPS.clear()
    _MODEL_STAMPS[key] = result
    return result


def local_axes(
    a: np.ndarray, b: np.ndarray, vecxz: Sequence[float] | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The element axes OpenSees Studio uses: from the element's own ``vecxz`` when it has one,
    else the runner's (picked from the element axis)."""
    x = (b - a) / np.linalg.norm(b - a)
    if vecxz is not None:
        vecxz = np.asarray(vecxz, dtype=float)
    elif abs(x[2]) > abs(x[0]):
        vecxz = np.array([1.0, 0, 0])
    else:
        vecxz = np.array([0, 0, 1.0])
    y = np.cross(vecxz, x)
    y /= np.linalg.norm(y)
    return x, y, np.cross(x, y)


def member_axes(axes: np.ndarray) -> np.ndarray:
    """The member axes 1, 2, 3 results are shown in (rows), from an element's analysis axes
    (rows x, y, z of :func:`local_axes`).

    The analysis gives a horizontal member local z up and its strong-axis inertia in Iy, so its
    gravity bending is My and its vertical shear Vz. Shown as the engineer reads them (axis 2
    up, gravity bending M3 and shear V2, as a column's strong-axis bending is M3), such a member
    is turned a quarter about its axis: 2 = z, 3 = -y. A member whose local y is the nearer to
    vertical (a column: neither is) keeps its axes. The design reads the analysis axes."""
    x, y, z = np.asarray(axes, dtype=float)
    if abs(z[2]) > abs(y[2]) + 1e-9:
        return np.array([x, z, -y])
    return np.array([x, y, z])


def to_member_axes(forces: np.ndarray, axes: np.ndarray) -> np.ndarray:
    """Section forces ``[..., N, Vy, Vz, T, My, Mz]`` in an element's analysis axes turned to
    its :func:`member_axes` (``[..., P, V2, V3, T, M2, M3]``)."""
    forces = np.asarray(forces, dtype=float)
    turn = member_axes(axes) @ np.asarray(axes, dtype=float).T
    return np.concatenate([forces[..., :3] @ turn.T, forces[..., 3:6] @ turn.T], axis=-1)


def pinned_twins(project: dict[str, Any]) -> dict[int, int]:
    """The twin nodes of pinned member ends (:func:`_release_simple_ends`) -> their joint's
    node, from the ``<member>/pin`` links of ``project``."""
    return {
        int(e["nodes"][1]): int(e["nodes"][0])
        for e in project.get("elements", [])
        if e.get("type") == "ZeroLength"
        and str(e.get("name") or "").split("#")[0].endswith("/pin")
        and len(e.get("nodes", [])) == 2
    }
