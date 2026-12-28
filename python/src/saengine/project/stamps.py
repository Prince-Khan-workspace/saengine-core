# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The stamps of a project's files that a derived part records, to tell later whether what it was
made from has changed: of what the part takes from the file, so other edits leave it current.

The workbench computes the same stamps (partSources.ts). Of the whole file, the building model and
the settings: :mod:`saengine.structural.model_basics`, :mod:`saengine.library.bim`.
"""

from __future__ import annotations

import json
import math
from typing import Any

from saengine.structural.model_basics import js_json, stamp

#: What the analysis model takes from ``07 MEP/mep.json`` (:func:`mep_stamp`); names and service
#: labels of its items are left out, as are the MEP IFC models. The plumbing's overhead tanks
#: (which load the model) are stamped as ``plumbingTanks``, the HVAC plant as ``hvacPlant`` and
#: the electrical equipment as ``electricalEquipment`` (with the supply's ``transformerType``,
#: which gives a transformer's typical weight, as ``transformerType``), the fire pumps as
#: ``firePumps`` (with the supply's ``standby``, which gives a standby set's typical weight, as
#: ``fireStandby``) and the overhead fire tanks as ``fireTanks`` when there are any.
MEP_MODEL_KEYS = ("contentsAs", "equipment", "openings", "shafts")
_MEP_LABELS = ("name", "service")


def mep_stamp(text: str) -> str:
    """The stamp an analysis model records for ``07 MEP/mep.json`` (key ``mep``): of what the
    model takes from it (:data:`MEP_MODEL_KEYS`, without the items' names and service labels),
    so editing an IFC model's entry or a label leaves the model current. The workbench computes
    the same (``mepModelStamp`` in partSources.ts); a text that is not a JSON object is stamped
    whole."""
    try:
        document = json.loads(text)
    except ValueError:
        return stamp(text)
    if not isinstance(document, dict):
        return stamp(text)
    content: dict[str, Any] = {}
    for key in MEP_MODEL_KEYS:
        if key not in document:
            continue
        value = document[key]
        if isinstance(value, list):
            value = [
                {k: v for k, v in item.items() if k not in _MEP_LABELS}
                if isinstance(item, dict)
                else item
                for item in value
            ]
        content[key] = value
    plumbing = document.get("plumbing")
    tanks = plumbing.get("tanks") if isinstance(plumbing, dict) else None
    overhead = (
        [t for t in tanks if isinstance(t, dict) and t.get("kind") == "overhead"]
        if isinstance(tanks, list)
        else []
    )
    if overhead:
        content["plumbingTanks"] = overhead
    hvac = document.get("hvac")
    plant = hvac.get("plant") if isinstance(hvac, dict) else None
    if isinstance(plant, list) and plant:
        content["hvacPlant"] = _unlabelled(plant)
    electrical = document.get("electrical")
    items = electrical.get("equipment") if isinstance(electrical, dict) else None
    if isinstance(items, list) and items:
        content["electricalEquipment"] = _unlabelled(items)
        supply = electrical.get("supply")
        if isinstance(supply, dict) and "transformerType" in supply:
            content["transformerType"] = supply["transformerType"]
    fire = document.get("fire")
    pumps = fire.get("pumps") if isinstance(fire, dict) else None
    if isinstance(pumps, list) and pumps:
        content["firePumps"] = _unlabelled(pumps)
        supply = fire.get("supply")
        if isinstance(supply, dict) and "standby" in supply:
            content["fireStandby"] = supply["standby"]
    fire_tanks = fire.get("tanks") if isinstance(fire, dict) else None
    fire_overhead = (
        [t for t in fire_tanks if isinstance(t, dict) and t.get("kind") == "overhead"]
        if isinstance(fire_tanks, list)
        else []
    )
    if fire_overhead:
        content["fireTanks"] = fire_overhead
    return stamp(js_json(content))


def _unlabelled(items: list[Any]) -> list[Any]:
    return [
        {k: v for k, v in item.items() if k not in _MEP_LABELS} if isinstance(item, dict) else item
        for item in items
    ]


#: Keys of an object type the analysis model does not take (N-X9): its bars and the design
#: overwrites are read by the design checks only, so a bar-only Apply keeps the analysis.
OBJECT_DESIGN_KEYS = ("reinforcement", "punchingReinforcement", "designOverwrites")


#: The key of an analysis model's recorded sources that lists the code pack tables its
#: derivation read (``settings_stamp``'s ``code_tables``); ``-`` for none.
CODE_TABLES_KEY = "codeTables"


def code_tables_text(tables: set[str] | frozenset[str]) -> str:
    """The recorded value of :data:`CODE_TABLES_KEY`."""
    return ",".join(sorted(tables)) or "-"


def code_tables_of(recorded: dict[str, str]) -> frozenset[str] | None:
    """The code pack tables a model's derivation read, from its recorded sources; None for a
    model derived before they were recorded (every override then counts)."""
    value = recorded.get(CODE_TABLES_KEY)
    if value is None:
        return None
    return frozenset(t for t in value.split(",") if t and t != "-")


def code_settings_stamp(text: str, code_tables: frozenset[str] | set[str]) -> str:
    """R3 staleness: the stamp a part downstream of the analysis (9 Substructure, 7 MEP, the
    drawings) records for the project settings: of the whole settings, but with the project's
    overrides (``codeOverrides``) of the code pack tables it read (``code_tables``) only, so a
    ramp slope its checks never read leaves it current. The workbench computes the same
    (``codeSettingsStamp`` in partSources.ts); a text that is not a JSON object is stamped whole,
    and one without overrides of other tables gets its whole text's stamp (as recorded before)."""
    from saengine.codes.overrides import restricted

    try:
        document = json.loads(text)
    except ValueError:
        return stamp(text)
    if not isinstance(document, dict) or not isinstance(document.get("codeOverrides"), dict):
        return stamp(text)
    overrides = restricted(document["codeOverrides"], code_tables)
    if overrides == document["codeOverrides"]:
        return stamp(text)
    kept = dict(document)
    if overrides:
        kept["codeOverrides"] = overrides
    else:
        del kept["codeOverrides"]
    return stamp(js_json(kept))


def objects_stamp(text: str) -> str:
    """The stamp an analysis model records for the object types (key ``objects``): of the types
    without :data:`OBJECT_DESIGN_KEYS` (N-X9). The workbench computes the same
    (``femObjectsStamp`` in partSources.ts); a text that is not a JSON object is stamped whole."""
    try:
        document = json.loads(text)
    except ValueError:
        return stamp(text)
    if not isinstance(document, dict):
        return stamp(text)
    objects = document.get("objects")
    if isinstance(objects, list):
        document = {
            **document,
            "objects": [
                {k: v for k, v in o.items() if k not in OBJECT_DESIGN_KEYS}
                if isinstance(o, dict)
                else o
                for o in objects
            ],
        }
    return stamp(js_json(document))


def bill_json(value: Any) -> str:
    """``value`` as JavaScript's ``JSON.stringify`` writes it (no spaces; numbers as JavaScript
    prints them), so the workbench stamps the same text (``boqMaterialsStamp``). Not
    ``model_basics.js_json``, which writes whole numbers beyond 2^53 with other digits."""
    if value is None or isinstance(value, bool):
        return json.dumps(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _bill_number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(bill_json(v) for v in value) + "]"
    return "{" + ",".join(f"{bill_json(str(k))}:{bill_json(v)}" for k, v in value.items()) + "}"


def _bill_number(x: float) -> str:
    """A float as JavaScript's ``Number.prototype.toString`` prints it (ECMA-262 Number::toString:
    the shortest round-trip digits, positional from 1e-6 up to 1e21, exponential beyond)."""
    if not math.isfinite(x):
        return "null"
    if x == 0:
        return "0"
    from decimal import Decimal

    sign = "-" if x < 0 else ""
    digits_t = Decimal(repr(abs(x))).normalize().as_tuple()
    digits = "".join(map(str, digits_t.digits))
    k = len(digits)
    n = k + int(digits_t.exponent)  # the decimal point after n digits
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        mantissa = digits[0] + ("." + digits[1:] if k > 1 else "")
        out = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + out


def materials_stamp(materials_text: str, ids: set[str]) -> str:
    """The stamp of the entries of ``ids`` in ``03 Materials/materials.json`` (in the file's
    order; the workbench computes the same, ``boqMaterialsStamp`` in partSources.ts)."""
    try:
        entries = [
            m
            for m in json.loads(materials_text).get("materials", [])
            if isinstance(m, dict) and m.get("id") in ids
        ]
    except (ValueError, AttributeError):
        return stamp(materials_text)
    return stamp(bill_json({"ids": sorted(ids), "materials": entries}))
