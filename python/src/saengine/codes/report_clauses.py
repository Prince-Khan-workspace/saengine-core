"""The clause references the report and its worksheets print (:mod:`saengine.codes.citations`),
and the code pack in force while they are built (:func:`in_force`)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from saengine.codes import context as code_context
from saengine.codes.citations import TABLE, after, code_name, paren, ref

__all__ = ["TABLE", "after", "code_name", "in_force", "paren", "ref"]


def _settings(root: Path) -> Any:
    """The project's settings, with the site class of its soil report when they say so."""
    from saengine.library.settings import ProjectSettings, read_soil_text, resolve_site_class

    text = (root / "02 Project Settings" / "project-settings.json").read_text(encoding="utf-8")
    settings, _ = resolve_site_class(
        ProjectSettings.model_validate_json(text), read_soil_text(root)
    )
    return settings


@contextmanager
def in_force(root: str | Path | None, settings: Any = None) -> Iterator[list[str]]:
    """Within the block the pack the project's settings choose is in force (its own packs
    looked for in ``root``). Yields the problems: when the pack cannot be used the default pack
    is in force and the list says so (the report prints it as a warning)."""
    problems: list[str] = []
    with code_context.project(root):
        if settings is None and root is not None:
            try:
                settings = _settings(Path(root))
            except Exception:  # noqa: BLE001 - no settings: the default pack
                settings = None
        try:
            pack = code_context.pack_for(settings, root)
        except Exception as error:  # noqa: BLE001 - the report goes on with the default pack
            pack = None
            problems.append(
                f"The project's code pack could not be used ({error}); the report cites "
                f"{code_context.code_name(code_context.default_pack())}."
            )
        with code_context.using(pack):
            yield problems
