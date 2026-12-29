"""Whether an analysis model and its results are current: the sources a model was derived from,
and the stamp of what the solver computed from. Run All (:mod:`.run_all`) keeps both up to date.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from saengine.design.kept_checks import ANALYSIS_INPUTS_FILE
from saengine.library.bim import source_stamp
from saengine.pipeline.status import fem_source_changed, recorded_sources
from saengine.project.folder import write_text
from saengine.structural.model_basics import model_stamp

#: ``DERIVATION_SOURCES``: the parts the model is derived from, their keys and labels.
DERIVATION_SOURCES = (
    ("bim", "bim", "Building Model"),
    ("settings", "settings", "Project Settings"),
    ("objects", "objects", "Object Types"),
    ("materials", "materials", "Materials"),
)
DERIVATION_INPUTS = (
    "bim",
    "settings",
    "objects",
    "materials",
    "soil",
    "mep",
    "substructure",
    "loads",
    "architecture",
)
THERMAL_FILE = "thermal.json"
SSI_FILE = "ssi.json"
FACES_FILE = "faces.json"


def mep_has_content(text: str | None) -> bool:
    """``mepHasContent`` (femDerivationBar.ts): equipment, openings or shafts, HVAC plant or
    electrical equipment."""
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return False
    if not isinstance(value, dict):
        return False

    def listed(item: Any) -> bool:
        return isinstance(item, list) and len(item) > 0

    hvac = value.get("hvac") if isinstance(value.get("hvac"), dict) else {}
    electrical = value.get("electrical") if isinstance(value.get("electrical"), dict) else {}
    fire = value.get("fire") if isinstance(value.get("fire"), dict) else {}
    return (
        any(listed(value.get(k)) for k in ("equipment", "openings", "shafts"))
        or listed(hvac.get("plant"))
        or listed(electrical.get("equipment"))
        or listed(fire.get("pumps"))
        or any(isinstance(t, dict) and t.get("kind") == "overhead" for t in fire.get("tanks") or [])
    )


def derivation_state(description: Any, texts: dict[str, str | None]) -> tuple[bool, list[str]]:
    """``derivationState``: whether the model was derived, and the labels of the sources
    changed since."""
    from saengine.project.stamps import code_tables_of, mep_stamp

    recorded = recorded_sources(description)
    tables = code_tables_of(recorded)
    changed = [
        label
        for part, key, label in DERIVATION_SOURCES
        if fem_source_changed(texts, part, recorded.get(key), tables)
    ]
    for part, label in (("soil", "Soil Report"), ("substructure", "Substructure")):
        if part in recorded:
            text = texts.get(part)
            if text is None or recorded[part] != source_stamp(text):
                changed.append(label)
    mep_text = texts.get("mep")
    if "mep" in recorded:
        if mep_text is None or recorded["mep"] != mep_stamp(mep_text):
            changed.append("MEP")
    elif recorded and mep_has_content(mep_text):
        changed.append("MEP")
    from saengine.pipeline.status import loads_have_content

    loads_text = texts.get("loads")
    if "loads" in recorded:
        if loads_text is None or recorded["loads"] != source_stamp(loads_text):
            changed.append("Line Loads")
    elif recorded and loads_have_content(loads_text):
        changed.append("Line Loads")
    from saengine.pipeline.status import architecture_has_content

    architecture_text = texts.get("architecture")
    if "architecture" in recorded:
        if architecture_text is None or recorded["architecture"] != source_stamp(architecture_text):
            changed.append("Architecture")
    elif recorded and architecture_has_content(architecture_text):
        changed.append("Architecture")
    return bool(recorded), changed


def results_folder(model: Path) -> Path:
    """``resultsFolder``: ``model.osmodel`` -> ``model.results`` beside it."""
    name = model.name
    stem = name[: -len(".osmodel")] if name.lower().endswith(".osmodel") else name
    return model.parent / f"{stem}.results"


def analysis_inputs_stamp(model: Path) -> str | None:
    """The stamp of what the solver computes from: the model without its meta
    (:func:`saengine.structural.model_basics.model_stamp`) and its side files (the temperature
    case, the soil springs, the support faces). None when the model cannot be read."""
    try:
        parts = [model_stamp(model.read_bytes())]
    except OSError:
        return None
    for name in (THERMAL_FILE, SSI_FILE, FACES_FILE):
        try:
            parts.append(
                f"{name}={source_stamp((model.parent / name).read_text(encoding='utf-8'))}"
            )
        except OSError:
            parts.append(f"{name}=")
    return source_stamp("\n".join(parts))


def results_current(model: Path) -> bool:
    """Whether the results beside ``model`` were computed from the same analysis: their
    manifest is there and the kept stamp (:data:`ANALYSIS_INPUTS_FILE`, written by Run All after
    the run) matches the model and its side files now."""
    out = results_folder(model)
    try:
        kept = json.loads((out / ANALYSIS_INPUTS_FILE).read_text(encoding="utf-8"))
        manifest = (out / "manifest.json").read_bytes()
    except (OSError, ValueError):
        return False
    return (
        isinstance(kept, dict)
        and kept.get("manifest") == source_stamp(manifest.decode("utf-8", errors="replace"))
        and kept.get("stamp") == analysis_inputs_stamp(model)
    )


def keep_analysis_inputs(model: Path) -> None:
    """Writes :data:`ANALYSIS_INPUTS_FILE` for the results just computed, or kept."""
    out = results_folder(model)
    manifest = (out / "manifest.json").read_bytes().decode("utf-8", errors="replace")
    write_text(
        out / ANALYSIS_INPUTS_FILE,
        json.dumps({"stamp": analysis_inputs_stamp(model), "manifest": source_stamp(manifest)})
        + "\n",
    )
