"""What a run of steps needs whichever program runs it: the order the steps wait for each other in,
the loop that runs them, and the steps of ``08 FEM`` (analysis, soil springs, design checks,
pushover). Run All (:mod:`.run_all`) adds the steps of the other parts; SAEngine FEM on its own
runs these alone (:func:`run_fem`).
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from saengine.codes import context as code_context
from saengine.pipeline import summaries as S
from saengine.pipeline.analysis_run import (
    PUSHOVER_FILE,
    STEP_IDS,
    STEP_LABELS,
    StepFailure,
    StepResult,
    _derive,
    _relative,
    run_analysis,
)
from saengine.pipeline.run_state import (
    SSI_FILE,
    keep_analysis_inputs,
    results_current,
    results_folder,
)
from saengine.pipeline.status import PartStatus, part_statuses
from saengine.project.folder import Project, open_project, write_text

#: Step statuses: done; done with something to look at (bars added, members not checked, a mesh
#: warning); nothing to do (up to date, nothing to check); could not be done; an unexpected
#: error; not run because a step it needs did not succeed.
STEP_STATUSES = ("ok", "warning", "skipped", "failed", "error", "notRun")
#: The steps each step needs (``STEP_NEEDS`` in runAll.ts): when one of them fails or is not run,
#: the step is not run either.
STEP_NEEDS: dict[str, tuple[str, ...]] = {
    "bim": (),
    "derive": ("bim",),
    "analysis": ("derive",),
    "ssi": ("analysis",),
    "substructure": ("analysis",),
    "design": ("analysis",),
    "pushover": ("derive",),
    "mep": ("bim",),
    "boq": ("bim",),
    "report": ("design",),
    "drawings": ("design",),
}


#: A progress callback: ``(step id, step index, step count, message or None)``.
Progress = Callable[[str, int, int, str | None], None]


@dataclass
class RunAllResult:
    """A run: its steps (every step of :data:`STEPS` asked for, in order), where it stopped, the
    status of each part as the sidebar shows it afterwards, and the app's one-line summary."""

    project: Project
    steps: list[StepResult]
    parts: list[PartStatus]
    stopped_at: str | None = None
    summary: str = ""
    #: Stopped by the engineer (``should_stop``) before ``stopped_at``; the steps from it on
    #: are ``notRun``.
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return self.stopped_at is None

    @property
    def failed(self) -> list[StepResult]:
        """The steps that failed (``failed`` or ``error``)."""
        return [s for s in self.steps if s.status in ("failed", "error")]

    def step(self, step_id: str) -> StepResult | None:
        return next((s for s in self.steps if s.id == step_id), None)

    def to_json(self) -> dict[str, Any]:
        return {
            "project": {
                "root": str(self.project.root),
                "name": self.project.name,
                "type": self.project.type,
            },
            "ok": self.ok,
            "stoppedAt": self.stopped_at,
            "cancelled": self.cancelled,
            "summary": self.summary,
            "steps": [s.to_json() for s in self.steps],
            "parts": [p.to_json() for p in self.parts],
        }


def _common() -> Any:
    from saengine.rpc import common

    return common


def _problems_only(raw: Any, keys: tuple[str, ...]) -> None:
    """``problemsOrResult``: an answer of only problems is a step failure."""
    problems = S.problems_only(raw, keys)
    if problems:
        raise StepFailure(" ".join(problems))


def _analysis(
    project: Project,
    step: StepResult,
    report: Callable[[str], None],
    analysed: Callable[[], None] | None = None,
) -> None:
    """The analysis step; ``analysed`` is called once the results stand (computed or kept),
    before the mesh check."""
    model = project.file("fem")
    if results_current(model):
        # X28/X19: the model was derived again from a change the analysis does not take (bars,
        # names): the results stand. The manifest is written again, unchanged, so the part list
        # sees results as new as the model (design_mode stamps it by content).
        manifest = results_folder(model) / "manifest.json"
        # R3-4: design checks made on these results stay as new as them (the part list said
        # "analysed: run the design checks" beside a current design).
        summary = results_folder(model) / S.DESIGN_SUMMARY_FILE
        try:
            kept_design = summary.stat().st_mtime >= manifest.stat().st_mtime
        except OSError:
            kept_design = False
        manifest.write_bytes(manifest.read_bytes())
        if kept_design:
            summary.write_bytes(summary.read_bytes())
        step.status = "skipped"
        step.message = "The analysis results are current: the analysis model did not change."
        step.outputs.append(_relative(project, results_folder(model)))
        if analysed:
            analysed()
        return
    outcome = run_analysis(model, report)
    if outcome["status"] != "done":
        raise StepFailure(outcome.get("message") or outcome["status"])
    # W4B-1: results no structure can have fail the step (and are not kept as current).
    from saengine.fem.results_check import implausible

    problem = implausible(model, results_folder(model))
    if problem:
        raise StepFailure(problem)
    keep_analysis_inputs(model)
    step.status = "ok"
    step.counts = {"cases": outcome["cases"]}
    step.message = f"Analysis complete: {outcome['cases']} case(s)."
    step.outputs.append(_relative(project, results_folder(model)))
    if analysed:
        analysed()
    # The mesh convergence check (``analysis.meshCheck``, saengine.fem.mesh_check): a warning,
    # never a stop, as the app's Run All.
    report("mesh check")
    check = _common().mesh_check(str(project.root))
    if check.get("problems"):
        step.counts["meshCheck"] = {"problems": check["problems"]}
    elif "skipped" not in check:
        step.counts["meshCheck"] = {
            "maxChangePercent": check.get("maxChangePercent"),
            "warning": bool(check.get("warning")),
            "note": check.get("note"),
        }
        if check.get("warning"):
            step.message += f" Warning: {check.get('note')}."
            step.status = "warning"


def _ssi(project: Project, step: StepResult) -> None:
    folder = project.file("fem").parent
    if not (folder / SSI_FILE).exists():
        step.message = "The supports are not soil springs."
        return
    raw = _common().ssi_compare(str(project.root))
    _problems_only(raw, ("periods",))
    step.status = "ok"
    step.message = "Fixed base compared with the soil springs."
    step.outputs.append("08 FEM/ssi-compare.json")


def _design(project: Project, step: StepResult) -> dict[str, Any]:
    model = project.file("fem")
    from saengine.pipeline import design_mode

    # The stamp is taken before the design reads the files (an edit meanwhile leaves the kept
    # checks stale); the checks are kept for the drawings (design-report.json).
    texts = design_mode.input_texts(model)
    try:
        stamp: str | None = design_mode.report_stamp(results_folder(model), model)
    except Exception:  # noqa: BLE001 - the checks are made without being kept
        stamp = None
    if stamp is None:
        report = _common().design_report(str(results_folder(model)), str(model))
    else:
        # The checks once, for the report here and the required steel below (design_mode);
        # with types without bars, the report without them reuses the checks' forces.
        from saengine.design.check import shared_demands

        with shared_demands():
            # Nothing to check without bars (B10-11): the step fails at once, and the checks
            # with assumed bars are made when Design Reinforcement proposes bars.
            if design_mode.unreinforced_report(model) is None:
                try:
                    design_mode.gathered(results_folder(model), model, stamp)
                except Exception:  # noqa: BLE001, S110 - the report is then made on its own
                    pass
            report = design_mode.checks(results_folder(model), model, stamp)
    if not report:
        raise StepFailure("The design checks are not available.")
    summary = S.record(report.get("summary"))
    no_bars = [str(t) for t in summary.get("noBars") or []]
    # The members alone: the totals also count the joints and the building's seismic checks.
    elements = S.record(summary.get("elements"))
    if not (elements.get("checked") if "checked" in elements else summary.get("checked")):
        # G1: a run that checked nothing is not "0 pass, 0 fail".
        reason = (
            f"the object types {', '.join(no_bars)} have no bars (8 FEM, Design Reinforcement "
            "proposes them)"
            if no_bars
            else "; ".join(map(str, (report.get("notes") or [])[:2]))
            or "no member could be checked"
        )
        raise StepFailure(f"The design checks checked nothing: {reason}.")
    if stamp is not None:
        design_mode.keep_report(results_folder(model), model, report, stamp)
    target = results_folder(model) / S.DESIGN_SUMMARY_FILE
    # With the stamps of the files the checks read: the part list calls the design stale when
    # they change, as the next Run All decides (R1-2 of re-walk 1).
    file = S.design_summary_file(design_mode.with_source(report, results_folder(model), texts))
    write_text(target, S.summary_text(file))
    step.outputs.append(_relative(project, target))
    if stamp is not None and (results_folder(model) / design_mode.REPORT_FILE).exists():
        step.outputs.append(_relative(project, results_folder(model) / design_mode.REPORT_FILE))
    step.status = "ok"
    step.counts = {
        k: file[k] for k in ("checked", "passed", "failed", "maxUtilisation", "governing")
    }
    step.message = f"{summary.get('passed')} pass, {summary.get('failed')} fail"
    counts = S.record(summary.get("counts"))
    members = S.record(counts.get("members"))
    if members:
        # N-X8: the run's one count, members and joints apart.
        joints = S.record(counts.get("joints"))
        step.message = f"{members.get('passed')} members pass, {members.get('failed')} fail"
        if joints.get("checked"):
            step.message += f"; {joints.get('checked')} joints, {joints.get('failed')} fail"
        step.counts["counts"] = counts
    # N-G1: failing or unchecked members never end as a clean step.
    if summary.get("failed") or members.get("notChecked"):
        step.status = "warning"
    # W4C-6 of usability walk 4: members (or parts of them) the code pack does not cover are
    # their own status, named here, never "no reinforcement" nor a failure.
    uncovered = [i for i in summary.get("notCovered") or [] if isinstance(i, dict)]
    skipped_uncovered = int(S.record(counts.get("notChecked")).get("notCovered") or 0)
    others = int(members.get("notChecked") or 0) - skipped_uncovered
    if others > 0 and not no_bars:
        step.message += f"; {others} members not checked"
    if uncovered:
        from saengine.design.check import not_covered_text

        step.status = "warning"
        step.counts["notCovered"] = len(uncovered)
        step.message += (
            f"; not covered by the code pack (not checked): {not_covered_text(uncovered)}"
        )
    if no_bars:
        # X29: members of types without bars are not checked; said, not hidden.
        step.status = "warning"
        step.counts["noBars"] = no_bars
        step.message += f"; not checked for want of bars: {', '.join(no_bars)}"
    # Design mode: the steel each element requires next to what is entered, kept beside the
    # results (design-required.json) for the Properties panel and the report. A failure here
    # is a note, not a stop: the checks above are the verdict.
    from saengine.design.kept_checks import REQUIRED_FILE
    from saengine.pipeline.design_mode import required_summary

    try:
        required = _common().design_required(str(results_folder(model)), str(model))
    except Exception as error:  # noqa: BLE001 - the checks stand without the required steel
        step.counts["requiredSteel"] = None
        step.message += f"; required steel not worked out ({str(error) or type(error).__name__})"
        return report
    steel = required_summary(required)
    step.counts["steelShort"] = steel["short"]
    step.counts["tooSmall"] = steel["tooSmall"]
    if (results_folder(model) / REQUIRED_FILE).exists():
        step.outputs.append(_relative(project, results_folder(model) / REQUIRED_FILE))
    if steel["short"]:
        step.message += f"; steel short in {len(steel['short'])} element(s)"
    if steel["tooSmall"]:
        step.message += f", {len(steel['tooSmall'])} section(s) too small"
    return report


def pushover_asked(settings_text: str | None) -> bool:
    """Whether the project settings ask for pushovers (Analysis model, Pushover ticked)."""
    try:
        value = json.loads(settings_text) if settings_text else None
    except ValueError:
        return False
    analysis = value.get("analysis") if isinstance(value, dict) else None
    return isinstance(analysis, dict) and bool(analysis.get("pushover"))


def pushover_not_derived(folder: Path) -> list[str]:
    """W4B-3: the notes of the last derivation (``08 FEM/model.derivation.json``) that say why
    it gave no pushover model (members without fiber sections: no bars yet; no height)."""
    try:
        data = json.loads((folder / "model.derivation.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    notes = data.get("notes") if isinstance(data, dict) else None
    pushover = [str(n) for n in notes or [] if str(n).startswith("pushover")]
    if not any("no pushover model" in n or "no height" in n for n in pushover):
        return []
    return [n.removeprefix("pushover:").strip() for n in pushover if "elastic" in n or "no " in n]


def pushover_early_stops(model: Path) -> list[str]:
    """The pushover cases of the run beside ``model`` that stopped before their target
    displacement (did not converge): their manifest warnings, or a line naming them."""
    try:
        manifest = json.loads((results_folder(model) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    stops = []
    for entry in manifest.get("cases") or []:
        if isinstance(entry, dict) and entry.get("early_stop"):
            stops.append(
                f"{entry.get('case_name')}: stopped at step {entry.get('completed_steps')} of "
                f"{entry.get('n_steps_requested')} (did not converge)"
            )
    return stops


def _pushover(project: Project, step: StepResult, report: Callable[[str], None]) -> None:
    """W4B-3: runs ``08 FEM/pushover.osmodel`` when the settings ask for pushovers, after the
    design checks; or says why it cannot (no pushover model: the derivation's reason)."""
    if not pushover_asked(project.text("settings")):
        step.message = "No pushover asked for (Project Settings, Analysis model)."
        return
    model = project.file("fem").parent / PUSHOVER_FILE
    reasons = pushover_not_derived(model.parent)
    if reasons or not model.is_file():
        step.status = "warning"
        step.counts = {"reasons": reasons}
        step.message = (
            "Pushover asked for but not run: no pushover model was derived"
            + (f" ({'; '.join(reasons)})" if reasons else "")
            + ". Members need bars for their fiber sections: give the object types bars "
            "(Design Reinforcement in 8 FEM) and run again."
        )
        return
    if results_current(model):
        step.status = "skipped"
        step.message = "The pushover results are current: the pushover model did not change."
    else:
        outcome = run_analysis(model, report)
        if outcome["status"] != "done":
            raise StepFailure(outcome.get("message") or outcome["status"])
        keep_analysis_inputs(model)
        step.status = "ok"
        step.counts = {"cases": outcome["cases"]}
        step.message = f"Pushover run: {outcome['cases']} case(s)."
    step.outputs.append(_relative(project, results_folder(model)))
    stops = pushover_early_stops(model)
    if stops:
        step.status = "warning"
        step.counts["earlyStops"] = stops
        step.message += " " + "; ".join(stops) + "."


def _seismic_design_ahead(project: Project, ahead: list[threading.Thread]) -> Callable[[], None]:
    """What the analysis step calls once its results stand: starts the design step's response
    spectrum run (:func:`saengine.pipeline.design_mode.seismic_design_run`: its modal-force
    cases run in OpenSees Studio's runner, a process of its own) on a thread, so it runs
    alongside the mesh check and the foundations instead of after them. The design step waits
    for the thread and then finds the run kept, as it would its own (the same files, the same
    run); a failure here is ignored, the design step runs it again and reports it."""
    model = project.file("fem")

    def run() -> None:
        from saengine.pipeline import design_mode

        try:
            design_mode.seismic_design_run(results_folder(model), model)
        except Exception:  # noqa: BLE001, S110 - the design step runs it again and reports it
            pass

    def start() -> None:
        if ahead:
            return
        # The thread runs in a copy of this context: the project's code packs (code_context).
        context = contextvars.copy_context()
        thread = threading.Thread(target=context.run, args=(run,), name="seismic-design")
        ahead.append(thread)
        thread.start()

    return start


def _summary(result: list[StepResult]) -> str:
    """The app's one line: "Done: 13 pass, 3 fail · foundations … · BOQ updated · report
    written", or, when a step failed, which one, why, and how many steps were not run."""
    by_id = {s.id: s for s in result}
    parts = []
    for step_id in ("design", "pushover", "substructure", "mep"):
        step = by_id.get(step_id)
        if step and step.status in ("ok", "warning"):
            parts.append(step.message)
    derive = by_id.get("derive")
    if derive and derive.status in ("ok", "warning"):
        parts.append("model derived")
    boq = by_id.get("boq")
    if boq and boq.status in ("ok", "skipped") and boq.message:
        parts.append(boq.message)
    report = by_id.get("report")
    if report and report.status in ("ok", "warning"):
        parts.append("report written")
    drawings = by_id.get("drawings")
    if drawings and drawings.status in ("ok", "warning"):
        parts.append(drawings.message)
    failed = [s for s in result if s.status in ("failed", "error")]
    if failed:
        not_run = sum(1 for s in result if s.status == "notRun")
        first = failed[0]
        line = (
            f"Run All failed at step {STEP_IDS.index(first.id) + 1} of {len(STEP_IDS)} "
            f"({first.label}): {first.message}"
        )
        if len(failed) > 1:
            line += f" (and {len(failed) - 1} more step(s) failed)"
        if not_run:
            line += f"; {not_run} step(s) not run"
        return line + (". Done: " + " · ".join(parts) if parts else ".")
    return "Done: " + " · ".join(parts) if parts else "Done."


def normalise_steps(steps: Iterable[str] | None) -> list[str]:
    """The steps asked for, in Run All's order; ``ValueError`` for an unknown one."""
    if steps is None:
        return list(STEP_IDS)
    wanted = {s.strip() for item in steps for s in item.split(",") if s.strip()}
    unknown = sorted(wanted - set(STEP_IDS))
    if unknown:
        raise ValueError(
            f"unknown step(s): {', '.join(unknown)} (the steps: {', '.join(STEP_IDS)})"
        )
    return [s for s in STEP_IDS if s in wanted]


#: The summary each step writes, removed when the step fails: the part list must not show the
#: previous run's verdict as the current one (G1).
STEP_SUMMARIES = {
    "design": ("fem", f"model.results/{S.DESIGN_SUMMARY_FILE}"),
    "substructure": ("substructure", S.SUBSTRUCTURE_SUMMARY_FILE),
    "mep": ("mep", S.MEP_SUMMARY_FILE),
}


def _remove_summary(project: Project, step_id: str) -> None:
    if step_id not in STEP_SUMMARIES:
        return
    part, relative = STEP_SUMMARIES[step_id]
    with contextlib.suppress(OSError):
        (project.file(part).parent / relative).unlink(missing_ok=True)


def run_steps(
    project: Project,
    results: list[StepResult],
    do: Callable[[StepResult, Callable[[str | None], None]], None],
    progress: Progress | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> RunAllResult:
    """Runs ``results`` in order with ``do(step, report)`` and fills them in; a step whose needs
    failed, or that comes after a stop, is not run."""
    from saengine.jobs import JobCancelled

    blocked: dict[str, str] = {}  # step id -> the failed step it waits for
    stopped: str | None = None  # the step the engineer stopped the run at
    for index, step in enumerate(results):
        if stopped is None and should_stop is not None and should_stop():
            stopped = step.id
        if stopped is not None:
            step.status = "notRun"
            step.message = "Not run: the run was stopped."
            continue
        waits = next((blocked[n] for n in STEP_NEEDS[step.id] if n in blocked), None)
        if waits is not None:
            step.status = "notRun"
            step.message = f"Not run: it needs the {STEP_LABELS[waits]} step, which failed."
            blocked[step.id] = waits
            continue

        def report(message: str | None, step=step, index=index) -> None:
            if progress:
                progress(step.id, index, len(results), message)

        report(None)
        started = time.monotonic()
        try:
            do(step, report)
        except JobCancelled:
            # The request was cancelled (actions/cancel): this step stopped where it checked.
            step.status = "notRun"
            step.message = "Stopped while it ran: run it again."
            stopped = step.id
            _remove_summary(project, step.id)
            step.seconds = time.monotonic() - started
            continue
        except StepFailure as failure:
            step.status = "failed"
            step.message = str(failure) or "failed"
        except Exception as error:  # noqa: BLE001 - reported as the step's error
            step.status = "error"
            step.message = f"{type(error).__name__}: {error}"
        if step.status in ("failed", "error"):
            blocked[step.id] = step.id
            _remove_summary(project, step.id)
        step.seconds = time.monotonic() - started
    failed = next((s.id for s in results if s.status in ("failed", "error")), None)
    if stopped is not None:
        done = [s.label for s in results if s.status not in ("notRun", "skipped")]
        summary = f"Stopped at {STEP_LABELS[stopped]}" + (
            f"; done before it: {', '.join(done)}." if done else "; no step was done."
        )
        return RunAllResult(
            project, results, part_statuses(project), failed or stopped, summary, cancelled=True
        )
    return RunAllResult(project, results, part_statuses(project), failed, _summary(results))


#: The steps of 08 FEM, which SAEngine FEM can run without the other programs.
FEM_STEPS = ("derive", "analysis", "ssi", "design", "pushover")


def run_fem(
    root: str | Path | Project,
    steps: Iterable[str],
    progress: Progress | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> RunAllResult:
    """The ``steps`` of 08 FEM on the project at ``root``, as Run All does them."""
    project = root if isinstance(root, Project) else open_project(root)
    wanted = normalise_steps(steps)
    if foreign := [STEP_LABELS[s] for s in wanted if s not in FEM_STEPS]:
        raise ValueError(f"not steps of the analysis: {', '.join(foreign)}")
    ahead: list[threading.Thread] = []
    analysed = _seismic_design_ahead(project, ahead) if "design" in wanted else None

    def do(step: StepResult, report: Callable[[str | None], None]) -> None:
        match step.id:
            case "derive":
                _derive(project, step)
            case "analysis":
                _analysis(project, step, report, analysed)
            case "ssi":
                _ssi(project, step)
            case "design":
                for thread in ahead:
                    thread.join()
                _design(project, step)
            case "pushover":
                _pushover(project, step, report)

    with code_context.project(project.root):
        try:
            return run_steps(project, [StepResult(s) for s in wanted], do, progress, should_stop)
        finally:
            for thread in ahead:
                thread.join()
