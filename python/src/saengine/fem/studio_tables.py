"""The result tables of OpenSees Studio's Results panel as plain JSON values."""

from __future__ import annotations

import math
from typing import Any


def _cell(value: Any) -> Any:
    """JSON has no inf/nan; send them as strings the workbench can display."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _table(table: Any, name: str) -> dict[str, Any]:
    return {
        "name": name,
        "title": table.title,
        "columns": list(table.columns),
        "rows": [[_cell(c) for c in row] for row in table.rows],
        "notes": list(table.notes),
    }


def _peak_table(results: Any, project: Any) -> Any:
    """Each node's largest displacement during a time history, from where it started."""
    import numpy as np
    from opensees_studio.services.result_tables import ResultTable

    table = ResultTable(
        "Peak displacements during the shaking",
        ["Node", "|ux| max", "|uy| max", "|uz| max", "At time (s)"],
    )
    times = np.asarray(results.time(), dtype=float)
    for node in project.nodes if project is not None else []:
        try:
            history = np.asarray(results.node_disp_history(node.id), dtype=float)
        except (KeyError, ValueError):
            continue
        if history.ndim != 2 or not len(history):
            continue
        moved = np.abs(history[:, :3] - history[0, :3])
        step = int(np.argmax(np.linalg.norm(moved, axis=1)))
        table.rows.append([node.id, *(float(v) for v in moved.max(axis=0)), float(times[step])])
    table.notes.append(
        "Displacements in the model's length unit, measured from the position under the dead "
        "loads, before the shaking."
    )
    return table


def tables_for(results: Any, project: Any) -> list[dict[str, Any]]:
    """The same tables, in the same order, as opensees-studio's Results panel."""
    from opensees_studio.services import result_tables as rt
    from opensees_studio.services.results import (
        ModalResults,
        PushoverResults,
        ResponseSpectrumResults,
        StaticResults,
        TransientResults,
    )

    if isinstance(results, StaticResults):
        tables = list(
            zip(
                rt.static_tables(results, project),
                ("Displacements", "Reactions", "Element forces"),
                strict=True,
            )
        )
        if results.n_steps > 1 and len(results.load_factors) and not results.stage_names:
            tables.append((rt.static_history_table(results, project), "Static history"))
    elif isinstance(results, PushoverResults):
        tables = list(
            zip(
                rt.pushover_tables(results, project),
                ("Curve", "Displacements", "Element forces"),
                strict=True,
            )
        )
    elif isinstance(results, ModalResults):
        tables = [(rt.modal_tables(results)[0], "Frequencies")]
    elif isinstance(results, ResponseSpectrumResults):
        combined, modes = rt.response_spectrum_tables(results, project)
        tables = [(combined, "Combined displacements"), (modes, "Modes")]
    elif isinstance(results, TransientResults):
        # Full histories are large: the 3D view plays them; the table holds each node's peaks.
        tables = [(_peak_table(results, project), "Peak displacements")]
    else:
        tables = []
    return [_table(table, name) for table, name in tables]
