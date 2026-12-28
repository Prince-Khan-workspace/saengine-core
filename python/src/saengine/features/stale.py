"""The warning of a feature whose results are older than the model."""

from __future__ import annotations

from typing import Any

from saengine.features import FeatureContext

STALE = "The model changed after this run: these are the old model's results. Run the analysis."


#: The last answer of :func:`stale_results` and the files it was for: it reads the whole model.
_judged: tuple[Any, bool] = (None, False)


def stale_results(ctx: FeatureContext) -> list[str]:
    """The warning when the model changed after the run whose results the feature has read."""
    global _judged
    used = ctx._cache.get("results")
    if used is None:
        return []
    out_dir, model_path = used
    files = (model_path, out_dir / "manifest.json", out_dir / "case-stamps.json")
    stamp = tuple((str(f), f.stat().st_mtime_ns if f.is_file() else None) for f in files)
    judged = _judged
    if judged[0] != stamp:
        from saengine.structural import results

        judged = _judged = (stamp, results.results_stale(out_dir, model_path))
    return [STALE] if judged[1] else []
