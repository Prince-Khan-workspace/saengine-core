"""The design checks kept with a run, while its inputs are unchanged."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import saengine
from saengine.structural.model_basics import model_stamp

#: The kept answer, in the results folder of the run.
REQUIRED_FILE = "design-required.json"


#: The kept design checks of the run (:func:`report`).
REPORT_FILE = "design-report.json"


#: The code pack tables the design work of the run has read (:func:`recording`): the project's
#: overrides of other tables do not enter the stamps (B10-33 of usability walk 3: a ramp slope
#: made Update Report check every member again).
CODE_TABLES_FILE = "design-code-tables.json"


#: What Run All keeps beside the results: the stamp of the model they were computed from
#: (``saengine.pipeline.run_all.ANALYSIS_INPUTS_FILE``).
ANALYSIS_INPUTS_FILE = "analysis-inputs.json"


#: Files of the results folder that are written from the results, not by the analysis: they do
#: not enter the stamp (writing them must not make the kept answer stale). The face forces
#: (``saengine.structural.end_zones.FACE_FORCES_FILE``) are written by the first design after a run,
#: after its stamp was taken; the column view's diagrams (``saengine.fem.member_detail.
#: CACHE_FILE``) when it is opened. Any other file counts, so an output of the analysis that is
#: new to this list makes the kept answers stale rather than wrongly current.
_DERIVED = frozenset(
    {
        REQUIRED_FILE,
        REPORT_FILE,
        "design-summary.json",
        "column-interaction.json",
        "story-response.json",
        "face-forces.json",
        ANALYSIS_INPUTS_FILE,
        CODE_TABLES_FILE,
    }
)


#: The same by path in the results folder: the response spectrum design's summary is written
#: again on every design (``saengine.structural.seismic_design.seismic_design`` keeps its run while
#: the model and the results do not change but rewrites the summary of it), so its time would
#: make every kept answer stale at once. The run it is made from is stamped. Its case file is
#: made from the model and the results, both stamped; a run that fails writes it again on
#: every design (on 25 storeys that made the design checks work everything out twice).
_DERIVED_PATHS = frozenset({"rs-design/seismic-design.json", "rs-design/rs-design.osmodel"})


#: The results' manifest, written by the solver at the end of a run.
RESULTS_MANIFEST = "manifest.json"


SETTINGS_FILE = "02 Project Settings/project-settings.json"


#: The part files the design checks and the foundation design read, relative to the project.
INPUT_FILES = (
    "01 Soil Report/soil-report.json",
    "02 Project Settings/project-settings.json",
    "03 Materials/materials.json",
    "04 Objects/objects.json",
    "06 BIM/bim.json",
    "09 Substructure/substructure.json",
)


def _pack_fingerprint(settings_text: str, root: Path, tables: frozenset[str] | None = None) -> str:
    """The fingerprint of the code pack the settings choose, with their overrides
    (:attr:`saengine.codes.registry.CodePack.fingerprint`); with ``tables``, with the overrides
    of those tables only; '' when it cannot be told."""
    from saengine.codes import context as code_context
    from saengine.codes import overrides as overrides_mod

    try:
        settings = json.loads(settings_text)
        settings = settings if isinstance(settings, dict) else {}
        pack = code_context.pack_for(settings, root)
        if tables is None:
            return pack.fingerprint
        read = overrides_mod.restricted(overrides_mod.of(settings), tables)
        return hashlib.sha1(
            f"{pack.base.fingerprint}|{overrides_mod.digest(read)}".encode()
        ).hexdigest()
    except Exception:  # noqa: BLE001 - a stamp never fails: the settings' own stamp is kept
        return ""


def learned_tables(out_dir: str | Path) -> frozenset[str] | None:
    """The code pack tables the design work of the run has read so far (:func:`recording`);
    None before any (every override then counts)."""
    try:
        data = json.loads((Path(out_dir) / CODE_TABLES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tables = data.get("tables") if isinstance(data, dict) else None
    if not isinstance(tables, list):
        return None
    return frozenset(str(t) for t in tables)


def inputs_stamp(
    out_dir: str | Path, project_path: str | Path, options: dict[str, Any] | None = None
) -> str:
    """A hash of everything :func:`saengine.design.design_required` works from."""
    digest = hashlib.sha256()

    def add(*parts: object) -> None:
        for part in parts:
            digest.update(part if isinstance(part, bytes) else str(part).encode("utf-8"))
            digest.update(b"\0")

    add(saengine.__version__, json.dumps(options or {}, sort_keys=True, default=str))
    tables = learned_tables(out_dir)
    project_path = Path(project_path)
    root = project_path.resolve().parent.parent
    model = project_path.resolve().relative_to(root).as_posix()
    for relative in (*INPUT_FILES, model):
        try:
            data = (root / relative).read_bytes()
        except OSError:
            add(relative, "missing")
            continue
        # The settings without the project's details and title block, the model without its
        # meta (name and source stamps): typing the engineer's name, or deriving the same model
        # again, leaves the kept checks current (X28).
        if relative == SETTINGS_FILE:
            from saengine.structural.model_basics import settings_stamp

            text = data.decode("utf-8", errors="replace")
            # Without the overrides of code tables the design does not read (B10-33).
            add(relative, settings_stamp(text, code_tables=tables))
            # The code pack's values (a user or project pack edited on disk, the overrides):
            # kept checks of another pack's values are not current (D7).
            add("codePack", _pack_fingerprint(text, root, tables))
        elif relative == model:
            add(relative, model_stamp(data))
        else:
            add(relative, data)
    out = Path(out_dir)
    if out.is_dir():
        for file in sorted(out.rglob("*")):
            relative = file.relative_to(out).as_posix()
            if (
                file.name in _DERIVED
                or relative in _DERIVED_PATHS
                or (file.name.startswith(".") and file.name.endswith(".tmp"))
                or not file.is_file()
            ):
                continue
            if relative == RESULTS_MANIFEST:
                # By content: Run All writes it again, unchanged, when it keeps the results of
                # a model derived again to the same analysis (``saengine.pipeline.run_all``).
                add(relative, file.read_bytes())
                continue
            stat = file.stat()
            add(relative, stat.st_size, stat.st_mtime_ns)
    return digest.hexdigest()


def kept(out_dir: str | Path, stamp: str, name: str = REQUIRED_FILE) -> dict[str, Any] | None:
    """The kept answer (``name``: :data:`REQUIRED_FILE` or :data:`REPORT_FILE`) when it was
    worked out from inputs with ``stamp``, else None."""
    try:
        data = json.loads((Path(out_dir) / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        isinstance(data, dict)
        and data.get("stamp") == stamp
        and isinstance(data.get("result"), dict)
    ):
        return data["result"]
    return None


def kept_report(out_dir: str | Path, project_path: str | Path) -> dict[str, Any] | None:
    """The kept design checks of the run while they are current, else None (cheap: no design,
    no response spectrum run)."""
    return kept(out_dir, inputs_stamp(out_dir, project_path), REPORT_FILE)
