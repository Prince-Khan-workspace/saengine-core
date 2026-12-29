"""The analysis model made from the project's parts, and the analysis itself in a process of its
own: the steps "derive" and "analysis" of Run All (:mod:`saengine.pipeline.run_all`), which Size
Steel Members also runs on a copy of the project.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from saengine.codes import context as code_context
from saengine.pipeline.run_state import (
    DERIVATION_INPUTS,
    DERIVATION_SOURCES,
    FACES_FILE,
    SSI_FILE,
    THERMAL_FILE,
    derivation_state,
    results_folder,
)
from saengine.project.folder import Project
from saengine.project.saving import ANY, read_part, save_parts

#: The steps, in order, with the names the app's status bar gives them.
STEPS: tuple[tuple[str, str], ...] = (
    ("bim", "building model"),
    ("derive", "analysis model"),
    ("analysis", "analysis"),
    ("ssi", "fixed-base run for the soil springs"),
    ("substructure", "foundation design"),
    ("design", "design checks"),
    ("pushover", "pushover"),
    ("mep", "MEP coordination, plumbing, HVAC, electrical and fire checks"),
    ("boq", "bill of quantities"),
    ("report", "report"),
    ("drawings", "drawings"),
)
STEP_IDS: tuple[str, ...] = tuple(s for s, _ in STEPS)
STEP_LABELS = dict(STEPS)


PUSHOVER_FILE = "pushover.osmodel"
HISTORY_FILE = "nonlinear-history.osmodel"  # B36


@dataclass
class StepResult:
    """One step of a run: ``status`` (:data:`STEP_STATUSES`), what happened, and its counts."""

    id: str
    status: str = "skipped"
    message: str = ""
    counts: dict[str, Any] = field(default_factory=dict)
    outputs: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def label(self) -> str:
        return STEP_LABELS[self.id]

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "message": self.message,
            "counts": self.counts,
            "outputs": self.outputs,
            "seconds": round(self.seconds, 3),
        }


class StepFailure(Exception):
    """A step that could not be done: Run All stops and says which (``StepFailure``)."""


def _relative(project: Project, path: Path) -> str:
    try:
        return path.relative_to(project.root).as_posix()
    except ValueError:
        return str(path)


def missing_hazard(settings_text: str | None, root: Path | None = None) -> str | None:
    """The settings' problem when the code pack takes the seismic hazard from the site's mapped
    values (SDS and SD1, or a hazard spectrum) and none is entered while a combination has
    earthquake: the earthquake cases would be empty (W4C-17 of usability walk 4: Run All
    reported "done" with them empty). None otherwise."""
    if not settings_text:
        return None
    from saengine.library.settings import ProjectSettings, problems

    try:
        settings = ProjectSettings.model_validate_json(settings_text)
    except ValueError:
        return None  # the settings' own errors are reported by their check
    if not any(
        abs(float(getattr(c, axis, 0) or 0)) > 0
        for c in settings.combinations
        for axis in ("EX", "EY")
    ):
        return None
    try:
        from saengine.library.settings import code_pack
        from saengine.structural import spectral_hazard as sh

        with code_context.project(root):
            pack = code_pack(settings)
            # Only the packs that take SDS / SD1 (or a hazard spectrum) from the site: a pack
            # on Z (ubc97's near-source data) still makes its earthquake cases.
            if not (sh.uses_mapped(pack) and sh.takes_mapped_values(pack)):
                return None
            found = [m for path, m in problems(settings) if path == "site.spectral"]
    except Exception:  # noqa: BLE001 - the pack's own problems are reported by its check
        return None
    return found[0] if found else None


def _derive(project: Project, step: StepResult) -> bool:
    texts = project.texts(DERIVATION_INPUTS)
    hazard = missing_hazard(texts.get("settings"), project.root)
    if hazard:
        raise StepFailure(
            f"The earthquake cases cannot be made: {hazard}. Enter them in 02 Project Settings "
            "> Site (or take the earthquake out of the combinations)."
        )
    model = project.file("fem")
    try:
        text, base = read_part(model)
    except (OSError, ValueError):
        text, base = None, ANY  # unreadable: made again
    try:
        description = json.loads(text or "").get("meta", {}).get("description")
    except (ValueError, AttributeError):
        description = None
    derived, changed = derivation_state(description, texts)
    if derived and not changed:
        step.status = "skipped"
        step.message = "The analysis model is up to date."
        return False
    missing = [label for part, _, label in DERIVATION_SOURCES if texts.get(part) is None]
    if missing:
        raise StepFailure(f"{', '.join(missing)} could not be read.")
    from saengine.fem.derive_project import derive_fem

    result = derive_fem(
        texts["bim"],
        texts["objects"],
        texts["materials"],
        texts["settings"],
        str(model.parent),
        texts.get("soil"),
        texts.get("mep"),
        texts.get("substructure"),
        texts.get("loads") or "",
        texts.get("architecture") or "",
    )
    if not result.get("text"):
        raise StepFailure("; ".join(result.get("problems") or []))
    # The model and the files that belong to it are saved together.
    folder = model.parent
    files = {
        folder / THERMAL_FILE: result.get("thermalText"),
        folder / SSI_FILE: result.get("ssiText"),
        folder / FACES_FILE: result.get("facesText"),
        model: result["text"],
    }
    if result.get("pushoverText"):
        files[folder / PUSHOVER_FILE] = result["pushoverText"]
    if result.get("historyText"):  # B36: written, not run by Run All (a long analysis)
        files[folder / HISTORY_FILE] = result["historyText"]
    save_parts(
        project.root,
        {_relative(project, path): text for path, text in files.items()},
        {_relative(project, model): base},
        "Run All: analysis model",
    )
    step.outputs += [_relative(project, path) for path, text in files.items() if text is not None]
    summary = result.get("summary") or {}
    step.counts = {
        "nodes": summary.get("nodes", 0),
        "elements": summary.get("elements", 0),
        "baseShear": summary.get("base_shear_kN", 0),
        "weight": summary.get("weight_kN", 0),
        "changed": changed if derived else [],
        "notes": list(result.get("notes") or []),
    }
    step.status = "ok"
    step.message = (
        f"Derived {summary.get('nodes', 0)} nodes and {summary.get('elements', 0)} elements; "
        f"base shear {float(summary.get('base_shear_kN', 0)):.1f} kN, seismic weight "
        f"{float(summary.get('weight_kN', 0)):.1f} kN."
    )
    # R4AC-9 (FA3): the forces in the project's display units (kip under US customary).
    try:
        from saengine.units import convert_text, units_at

        step.message = convert_text(step.message, units_at(project.root))
    except Exception:  # noqa: BLE001, S110 - the message stays in SI
        pass
    return True


def run_analysis(
    model: Path,
    report: Callable[[str], None] | None = None,
    python: str | None = None,
) -> dict[str, Any]:
    """Runs every case of ``model`` with OpenSees Studio's runner, as the app does: validates
    it, runs ``python -P -u -m opensees_studio.run --project … --cases … --out … --reuse``
    (``-P``: the project folder, the working folder, is not on ``sys.path``) and reads its event
    lines. ``--reuse``: the runner keeps the previous run's results of the cases whose model and
    definition did not change and removes the rest of that run; it runs the other cases, in
    parallel processes on large models.
    Returns ``{"status": "done"|"invalid"|"empty"|"failed", "cases", "message"?}``."""
    from saengine.rpc.common import validate_project

    validation = validate_project(str(model))
    summary = validation.get("summary")
    if not validation.get("ok") or not summary:
        errors = "; ".join(validation.get("errors") or [])
        return {
            "status": "invalid",
            "cases": 0,
            "message": f"The model cannot be analyzed: {errors}",
        }
    case_ids = [case["id"] for case in summary.get("analyses", [])]
    if not case_ids:
        return {"status": "empty", "cases": 0, "message": "The model defines no analysis cases."}
    out_dir = results_folder(model)
    # ``-P`` (and PYTHONSAFEPATH for any process the runner starts): the working folder is the
    # project's, which a received project or a .civil archive fills, so it must not be on
    # sys.path, or a planted ``opensees_studio`` package would run in place of the solver.
    args = [
        python or sys.executable, "-P", "-u", "-m", "opensees_studio.run",
        "--project", str(model), "--cases", *map(str, case_ids), "--out", str(out_dir),
        "--reuse",
    ]  # fmt: skip
    env = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONSAFEPATH": "1",
    }
    # ``-P`` leaves PYTHONPATH alone: a relative entry (".", say) would name the project's
    # folder in the child, so each entry is made absolute against this process's folder.
    if os.environ.get("PYTHONPATH"):
        env["PYTHONPATH"] = os.pathsep.join(
            str(Path(entry).resolve())
            for entry in os.environ["PYTHONPATH"].split(os.pathsep)
            if entry
        )
    last_error: str | None = None
    names: dict[int, str] = {}
    running: dict[Any, str] = {}  # the step of each case running, by case id
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with subprocess.Popen(
        args,
        cwd=model.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=flags,
    ) as child:
        assert child.stdout is not None
        for line in child.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue  # plain output: the app shows it in its log
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "error":
                last_error = str(event.get("message"))
            elif kind == "case_started":
                names[event.get("case_id")] = str(event.get("case_name", ""))
                if report:
                    report(f"{event.get('case_name')} ({_case_type(event.get('case_type'))})")
            elif kind == "progress" and report:
                # Re-walk 4 R4B-4: cases run in parallel processes (the pushovers in X and Y)
                # interleave their progress; each line names every running case's step, so the
                # text does not flip between them.
                case_id = event.get("case_id")
                running[case_id] = (
                    f"{names.get(case_id, '')}: step {event.get('step')} of {event.get('total')}"
                )
                report("; ".join(running.values()))
            elif kind == "case_finished":
                running.pop(event.get("case_id"), None)
                if report:
                    report(f"{event.get('case_name')} finished")
        code = child.wait()
    if code != 0:
        message = last_error or f"The solver process exited unexpectedly (exit code {code})."
        return {"status": "failed", "cases": 0, "message": message}
    return {"status": "done", "cases": len(case_ids)}


def _case_type(value: Any) -> str:
    """``caseTypeLabel``: "Static" of "StaticCase"."""
    text = str(value or "")
    return text.removesuffix("Case")
