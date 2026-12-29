# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The JSON-RPC methods every program's engine has (registered by :mod:`saengine.rpc.host`):

- ``saengine/info`` -> versions of the backend stack
- ``saengine/jobs`` ``{}`` -> ``{jobs: [{id, method, seconds, note, noteSeconds}]}``: the requests
  the server is working on and what each is doing (:mod:`saengine.jobs`), answered on the
  server's own thread; the design work runs in threads of its own (``_DESIGN_WORKERS``)
- ``saengine/cancelJobs`` ``{methods}`` -> ``{cancelled}``: cancels the running requests of
  those methods; their work stops at its next check (``saengine.jobs.check``)
- ``library/check`` ``{kind, text, materialsText?}`` -> rule violations in a library file
- ``library/limits`` ``{kind?, projectRoot?}`` -> ``{rules}``: the input guardrails with the
  limits of the project's code pack filled in (``saengine.library.guardrails.resolved_rules``),
  which the editors and the New Project wizard check each field against as it is typed
- ``hazard/offers`` ``{settingsText, soilText?, root?, latitude?, longitude?}`` -> ``{ok,
  codePack, coordinates, params, providers: [{id, service, host, url, query, problem?}],
  manualNote}``: the code pack's hazard services and the exact query (no network; alpha 9 C22)
- ``hazard/lookup`` ``{settingsText, provider, consent, soilText?, root?, latitude?,
  longitude?}`` -> ``{ok, values, source}`` or ``{ok: false, code, message}``: the site's
  values from the service (only the coordinates and code parameters are sent; refused
  without ``consent``; in a worker thread)
- ``project/exportArchive`` ``{projectRoot, outPath, includeResults?, includeVersions?,
  includeExports?, note?, saengineVersion?, program?}`` -> ``{path, size, files, skipped,
  problems}``: the project as one ``.civil`` file (``saengine.project.archive``; in a worker
  thread). ``program`` is the ``{name, version}`` of the program that writes it;
  ``saengineVersion`` stays the core's, which is what an engine compares when it opens one
- ``project/inspectArchive`` ``{path, currentVersion?, verify?}`` -> ``{manifest, problems, ok}``
- ``project/importArchive`` ``{path, destParent, name?, overwrite?, currentVersion?, migrate?}``
  -> ``{root, name, files, problems, migrated, pending}`` (in a worker thread)
- ``codes/list`` ``{root?}`` -> every code pack (``PackInfo``: built-in, the user's, the
  project's, shadowed ones included); ``codes/show`` ``{id, root?}`` -> the pack in force with
  its manifest; ``codes/new`` ``{id, name, extends, scope?, dest?, root?}`` -> ``{path}`` of a new
  pack's skeleton; ``codes/install`` ``{path, scope, root?}``; ``codes/validate`` ``{path,
  root?}``; ``codes/trust`` ``{id, trusted, root?, kind?, what?}`` (``saengine.codes``). Every request with a
  ``projectRoot``/``root``/``projectPath``/``modelFolder``/``outDir`` runs with that project's
  own code packs available (:mod:`saengine.codes.context`).
- ``versions/status`` ``{projectRoot}``, ``versions/list`` ``{projectRoot, limit?}``,
  ``versions/save`` ``{projectRoot, message, author?, issued?, label?}``, ``versions/diff``
  ``{projectRoot, fromVersion?, toVersion?}``, ``versions/restore`` ``{projectRoot, version, parts?, author?,
  commit?, ownParts?}`` (``ownParts``: the part ids the calling program owns; a restore of any
  other part, or of the whole project, is then refused), ``versions/markIssued``
  ``{projectRoot, version, label, author?}``: the project's
  version history (``saengine.project.versions``; in threads of their own, one operation at a
  time per project, so a long save never holds up the other methods)
- ``share/status`` ``{projectRoot, user?, fetch?}``, ``share/connect`` ``{projectRoot,
  location, author?}``, ``share/disconnect``, ``share/join`` ``{location, target}``,
  ``share/sync`` ``{projectRoot, author?, resolutions?, user?}``, ``share/lock`` /
  ``share/unlock`` ``{projectRoot, part, user?, note?|force?}``, ``share/heartbeat``
  ``{projectRoot, user?, part?, leaving?}``: the office copy of the versions
  (``saengine.project.share``), in the versions threads.
- ``actions/list`` ``{kind?}`` -> the actions' catalogue (each with ``kind`` and ``writes``);
  ``actions/run`` ``{projectRoot, steps, overrides?, write?, stopOnError?}`` -> a batch's
  ``{ok, results, changes, failed_step, written, cancelled, version}``; ``actions/cancel``
  ``{}`` -> ``{cancelled}`` stops the batches in progress before their next step (a Run All at
  its next step boundary); they answer what was done (``saengine.actions``); a
  separate program has those that change its own parts
- ``features/list``, ``features/run``, ``features/context``, ``features/locate``: the ribbon's buttons,
  their inputs and runs (:mod:`saengine.features`)

A refused archive or versions operation answers ``{ok: false, code, message, problems}``.
"""

from __future__ import annotations

import asyncio
import json
import platform
from importlib import metadata
from pathlib import Path
from typing import Any

import saengine
from saengine import jobs
from saengine.jsonable import finite


def _first_line(error: BaseException) -> str:
    text = str(error).strip()
    return text.splitlines()[0] if text else type(error).__name__


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def info() -> dict[str, Any]:
    """Versions of the backend stack, for the workbench's runtime check."""

    def version(dist: str) -> str | None:
        try:
            return metadata.version(dist)
        except metadata.PackageNotFoundError:
            return None

    return {
        "saengine": saengine.__version__,
        "openseesStudio": version("opensees-studio"),
        "openseespy": version("openseespy"),
        "python": platform.python_version(),
    }


def check_library(
    kind: str, text: str, materials_text: str | None = None, settings_text: str | None = None
) -> dict[str, Any]:
    from saengine.library.check import check_library as check

    if kind not in (
        "materials",
        "objects",
        "settings",
        "floorPlan",
        "structure",
        "bim",
        "reportTemplate",
        "worksheet",
        "rates",
        "carbon",
    ):
        raise ValueError(f"unknown library kind: {kind}")
    return {"problems": check(kind, text, materials_text, settings_text)}  # type: ignore[arg-type]


def library_limits(kind: str | None = None) -> dict[str, Any]:
    """The input guardrails with the code pack in force's limits (U2): ``{rules}``."""
    from saengine.library.guardrails import resolved_rules

    return {"rules": resolved_rules(kind=kind)}


def _coordinate(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def hazard_offers(
    settings_text: str | None,
    soil_text: str | None = None,
    root: str | None = None,
    latitude: Any = None,
    longitude: Any = None,
) -> dict[str, Any]:
    """Alpha 9 C22: the hazard services of the project's code pack and the exact query each
    would be sent for the site (no network; ``saengine.geo.hazard_lookup.offers``)."""
    from saengine.geo.hazard_lookup import offers

    return offers(settings_text, soil_text, root, _coordinate(latitude), _coordinate(longitude))


def hazard_lookup(
    settings_text: str | None,
    provider: str,
    consent: Any,
    soil_text: str | None = None,
    root: str | None = None,
    latitude: Any = None,
    longitude: Any = None,
) -> dict[str, Any]:
    """Alpha 9 C22: asks the provider for the site's hazard values (only the coordinates and
    the code parameters are sent; refused without ``consent`` true). The answer's values and
    the record to keep (``saengine.geo.hazard_lookup.lookup``); nothing is written."""
    from saengine.geo.hazard_lookup import lookup

    return lookup(
        settings_text,
        provider,
        consent is True,
        soil_text,
        root,
        _coordinate(latitude),
        _coordinate(longitude),
    )


def _refusal(error: Exception) -> dict[str, Any]:
    """An archive or versions operation that was refused, as the workbench reads it:
    ``{ok: false, code, message, problems}`` (the message is written for the engineer)."""
    problems = list(getattr(error, "problems", None) or [])
    return {
        "ok": False,
        "code": getattr(error, "code", None) or (problems[0].get("code") if problems else None),
        "message": str(error),
        "problems": problems,
    }


def _part_statuses(project_root: str) -> dict[str, Any] | None:
    """The sidebar's status of each part, from the program here that can tell it; the archive is
    written without them when there is none."""
    from saengine.rpc import programs

    for program in programs.installed():
        if hasattr(program, "part_statuses"):
            return program.part_statuses(project_root)
    return None


def project_export_archive(
    project_root: str,
    out_path: str,
    include_results: bool = False,
    include_versions: bool = False,
    include_exports: bool = True,
    note: str | None = None,
    saengine_version: str | None = None,
    program: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Writes the project into one ``.civil`` file (``saengine.project.archive.export_project``):
    ``{path, size, files, skipped, problems}``, or a refusal (:func:`_refusal`). ``program``:
    ``{name, version}`` of the program that asks, for the archive's manifest."""
    from saengine.project.archive import ArchiveError, export_project

    try:
        return export_project(
            project_root,
            out_path,
            include_results=include_results,
            include_versions=include_versions,
            include_exports=include_exports,
            note=note,
            statuses=_part_statuses(project_root),
            saengine_version=saengine_version,
            program=program,
        )
    except (ArchiveError, OSError) as error:
        return _refusal(error)


def project_inspect_archive(
    path: str, current_version: str | None = None, verify: bool = True
) -> dict[str, Any]:
    """What a ``.civil`` file holds: ``{manifest|null, problems, ok, files, size}``."""
    from saengine.project.archive import ArchiveError, inspect_archive

    try:
        return inspect_archive(path, current_version, verify)
    except (ArchiveError, OSError) as error:
        return _refusal(error)


def project_import_archive(
    path: str,
    dest_parent: str,
    name: str | None = None,
    overwrite: bool = False,
    current_version: str | None = None,
    migrate: bool = True,
) -> dict[str, Any]:
    """Unpacks a ``.civil`` file into ``<dest_parent>/<name>``: ``{root, name, files, problems
    (warnings), migrated, pending, renamed?}``, or a refusal (nothing is left behind)."""
    from saengine.project.archive import ArchiveError, import_project

    try:
        return import_project(path, dest_parent, name, overwrite, current_version, migrate)
    except (ArchiveError, OSError) as error:
        return _refusal(error)


def _versions_call(call: Any) -> dict[str, Any]:
    from saengine.project.versions import VersionsError

    try:
        return call()
    except VersionsError as error:
        return _refusal(error)


def versions_status(project_root: str) -> dict[str, Any]:
    """What changed since the last version (``saengine.project.versions.status``)."""
    from saengine.project import versions

    return _versions_call(lambda: versions.status(project_root))


def versions_list(project_root: str, limit: int = 200) -> dict[str, Any]:
    """The versions, newest first: ``{versions, count, more}``."""
    from saengine.project import versions

    return _versions_call(lambda: versions.list_versions(project_root, int(limit)))


def versions_save(
    project_root: str,
    message: str,
    author: str | None = None,
    issued: bool = False,
    label: str | None = None,
) -> dict[str, Any]:
    """Saves the project's current files as a version: ``{version, created, initialized}``."""
    from saengine.project import versions

    return _versions_call(
        lambda: versions.save(project_root, message, author=author, issued=issued, label=label)
    )


def versions_diff(project_root: str, a: str | None = None, b: str | None = None) -> dict[str, Any]:
    """Two versions (or a version and the current files, ``b`` omitted) compared part by part."""
    from saengine.project import versions

    return _versions_call(lambda: versions.diff(project_root, a, b or versions.WORKING))


def versions_restore(
    project_root: str,
    version: str,
    parts: list[str] | None = None,
    author: str | None = None,
    commit: bool = True,
    own_parts: list[str] | None = None,
) -> dict[str, Any]:
    """Brings back the files of ``parts`` (all when omitted) from ``version``, as a new change.
    With ``own_parts``, the parts the calling program owns, any other part is refused."""
    from saengine.project import versions

    return _versions_call(
        lambda: versions.restore(
            project_root, version, parts=parts, author=author, commit=commit, own_parts=own_parts
        )
    )


def versions_mark_issued(
    project_root: str, version: str, label: str, author: str | None = None
) -> dict[str, Any]:
    """Marks ``version`` as issued with ``label``: ``{version, tag}``."""
    from saengine.project import versions

    return _versions_call(lambda: versions.mark_issued(project_root, version, label, author=author))


def share_status(project_root: str, user: str | None = None, fetch: bool = True) -> dict[str, Any]:
    """The office copy: ``{shared, location, kind, ahead, behind, locks, people, problems}``."""
    from saengine.project import share

    return _versions_call(lambda: share.status(project_root, user=user, fetch=fetch))


def share_connect(project_root: str, location: str, author: str | None = None) -> dict[str, Any]:
    """Shares the project at a shared folder or git server address, then syncs."""
    from saengine.project import share

    return _versions_call(lambda: share.connect(project_root, location, author=author))


def share_disconnect(project_root: str) -> dict[str, Any]:
    """Stops syncing this copy."""
    from saengine.project import share

    return _versions_call(lambda: share.disconnect(project_root))


def share_join(location: str, target: str) -> dict[str, Any]:
    """Copies a shared project into the new folder ``target``: ``{projectRoot}``."""
    from saengine.project import share

    return _versions_call(lambda: share.join(location, target))


def share_sync(
    project_root: str,
    author: str | None = None,
    resolutions: dict[str, str] | None = None,
    user: str | None = None,
) -> dict[str, Any]:
    """Saves, fetches, merges per part file and sends: ``{state, received, sent, conflicts}``."""
    from saengine.project import share

    return _versions_call(
        lambda: share.sync(project_root, author=author, resolutions=resolutions, user=user)
    )


def share_lock(
    project_root: str, part: str, user: str | None = None, note: str | None = None
) -> dict[str, Any]:
    """Takes the lock of a part in the shared folder: ``{lock}``."""
    from saengine.project import share

    return _versions_call(lambda: share.lock(project_root, part, user=user, note=note or ""))


def share_unlock(
    project_root: str, part: str, user: str | None = None, force: bool = False
) -> dict[str, Any]:
    """Releases (or with ``force`` breaks) the lock of a part: ``{released, was}``."""
    from saengine.project import share

    return _versions_call(lambda: share.unlock(project_root, part, user=user, force=force))


def share_heartbeat(
    project_root: str, user: str | None = None, part: str | None = None, leaving: bool = False
) -> dict[str, Any]:
    """Keeps (or with ``leaving`` ends) this engineer's presence: ``{available, people}``."""
    from saengine.project import share

    return _versions_call(
        lambda: share.heartbeat(project_root, user=user, part=part, leaving=leaving)
    )


def _pack_root(root: str | None) -> Path | None:
    from saengine.codes import context as code_context

    return code_context.find_project_root(root) if root else None


def _pack_info(info: Any, root: Path | None) -> dict[str, Any]:
    """A :class:`saengine.codes.PackInfo` as the Code Packs page reads it, with the manifest's
    author, licence, description and sources when the pack's pack.json can be read."""
    from saengine.codes.manifest import MANIFEST_FILE, PackManifest

    result = info.model_dump(mode="json")
    try:
        manifest = PackManifest.model_validate_json(
            (Path(info.path) / MANIFEST_FILE).read_text(encoding="utf-8-sig")
        )
    except (OSError, ValueError):
        return result
    result.update(
        author=manifest.author,
        licence=manifest.licence,
        description=manifest.description,
        sources=[s.model_dump(mode="json", exclude_none=True) for s in manifest.sources],
        clauses=manifest.clauses,
    )
    return result


def codes_list(root: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
    """Every code pack found (built-in, the user's, the project's), shadowed ones included.

    ``kind``: a package kind (``designCode``, the default, ``structureTemplate``,
    ``buildingTemplate``), or ``all`` for every kind with each manifest's author, licence and
    description (the Packages page)."""
    from saengine.codes import registry
    from saengine.codes.manifest import KINDS

    base = _pack_root(root)
    if kind == "all":
        return [_pack_info(p, base) for p in registry.list_packs(base, None)]
    wanted = kind if kind in KINDS else "designCode"
    return [p.model_dump(mode="json") for p in registry.list_packs(base, wanted)]


def codes_templates(kind: str, root: str | None = None) -> dict[str, Any]:
    """The templates of the installed packages: ``structureTemplate`` → the Generate panel's
    presets, ``buildingTemplate`` → the wizard's specifications and the full templates
    (:mod:`saengine.codes.catalogue`)."""
    from saengine.codes import catalogue

    base = _pack_root(root)
    if kind == "structureTemplate":
        return catalogue.structure_presets(base)
    return catalogue.building_templates(base)


def codes_coded_geometry(
    package: str,
    file: str,
    values: dict[str, Any] | None = None,
    root: str | None = None,
    member_type: str | None = None,
) -> dict[str, Any]:
    """The geometry of a coded structure template (:func:`saengine.codes.coded.coded_geometry`),
    to preview and insert like a built-in shape's; ``{problems}`` when it cannot be made."""
    from saengine.codes.coded import coded_geometry

    return coded_geometry(package, file, values or {}, _pack_root(root), member_type=member_type)


def codes_check_template(path: str, author: str = "") -> dict[str, Any]:
    """``{ok, problems}``: whether the archive may be opened as a full building template
    (:func:`saengine.project.archive.template_problems`, plus :func:`inspect_archive`)."""
    from saengine.project.archive import inspect_archive, template_problems

    result = inspect_archive(path)
    problems = [*result.get("problems", []), *template_problems(path, author)]
    errors = [p for p in problems if p.get("severity", "error") == "error"]
    return {"ok": not errors, "problems": problems}


def codes_remove(
    pack_id: str, scope: str = "user", kind: str | None = None, root: str | None = None
) -> dict[str, Any]:
    """Removes the user's (or the project's) package ``pack_id`` of ``kind``: ``{ok, path}``."""
    from saengine.codes import CodePackError, registry
    from saengine.codes.manifest import KINDS

    base = _pack_root(root)
    try:
        folder = registry.uninstall(
            pack_id,
            "project" if scope == "project" else "user",
            base,
            kind if kind in KINDS else "designCode",
        )
    except (CodePackError, OSError) as error:
        return _refusal(error)
    return {"ok": True, "id": pack_id, "path": str(folder)}


def codes_show(pack_id: str, root: str | None = None) -> dict[str, Any]:
    """The pack in force with this id, with its manifest's details."""
    from saengine.codes import CodePackError, registry

    base = _pack_root(root)
    try:
        return _pack_info(registry.info(pack_id, base), base)
    except CodePackError as error:
        return _refusal(error)


def codes_choices(pack_id: str, root: str | None = None) -> dict[str, Any]:
    """The entries of the Project Settings lists (towns, area uses, structural systems, site
    classes) under the pack ``pack_id`` (:func:`saengine.library.settings.pack_choices`):
    ``{id, name, choices: {list: [{id, label}]}}``."""
    from saengine.codes import CodePackError
    from saengine.codes import context as code_context
    from saengine.library.settings import pack_choices

    try:
        pack = code_context.pack_for({"codePack": pack_id}, _pack_root(root))
    except CodePackError as error:
        return _refusal(error)
    units = None
    if root:
        # Walk 4 (W4A-19/20): the labels in the display units of the project under this pack.
        from saengine.units import units_at

        shown = units_at(root)
        units = shown if not shown.si else None
    return {"id": pack.id, "name": pack.edition or pack.name, "choices": pack_choices(pack, units)}


def codes_settings_for_pack(
    settings_text: str, pack_id: str, root: str | None = None
) -> dict[str, Any]:
    """C7: the project settings ``settings_text`` switched to the code pack ``pack_id``
    (:func:`saengine.library.settings.settings_for_pack`: the choices the pack does not list
    become its defaults, the area loads and combinations the pack's): ``{settings}`` (JSON), or
    a refusal."""
    import json

    from pydantic import ValidationError

    from saengine.codes import CodePackError
    from saengine.codes import context as code_context
    from saengine.library.settings import settings_for_pack

    try:
        with code_context.project(_pack_root(root)):
            settings = settings_for_pack(json.loads(settings_text), pack_id)
    except (CodePackError, ValidationError, ValueError) as error:
        return _refusal(error)
    return {"settings": settings.model_dump(mode="json", by_alias=True, exclude_none=True)}


def codes_combinations(settings_text: str, root: str | None = None) -> dict[str, Any]:
    """W4A-2: the strength combinations the code pack the settings choose (unsaved edits
    included, ``settings_text``; with the project's overrides) generates for the project
    (:func:`saengine.library.settings.project_strength_combinations`): ``{id, name,
    combinations, fromPack}``, ``fromPack`` whether the settings' combinations are those
    already; or a refusal."""
    import json

    from pydantic import ValidationError

    from saengine.codes import CodePackError
    from saengine.codes import context as code_context
    from saengine.library.settings import (
        ProjectSettings,
        combinations_from_pack,
        project_strength_combinations,
    )

    try:
        settings = ProjectSettings.model_validate(json.loads(settings_text))
        with code_context.project(_pack_root(root)):
            pack = code_context.pack_for(settings, strict=True)
            rows = project_strength_combinations(settings, pack)
            same = combinations_from_pack(settings, pack)
    except (CodePackError, ValidationError, ValueError) as error:
        return _refusal(error)
    return {
        "id": pack.id,
        "name": pack.edition or pack.name,
        "combinations": [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in rows],
        "fromPack": same,
    }


def codes_area_loads(settings_text: str, root: str | None = None) -> dict[str, Any]:
    """W4A-22: the project's area loads with the live loads of the code pack the settings
    choose (:func:`saengine.library.settings.area_loads_from_pack`): ``{id, name, areaLoads,
    changed, fromPack}``, ``changed`` the ids whose live load differs from the pack's,
    ``fromPack`` whether none does; or a refusal."""
    import json

    from pydantic import ValidationError

    from saengine.codes import CodePackError
    from saengine.codes import context as code_context
    from saengine.library.settings import ProjectSettings, area_loads_from_pack

    try:
        settings = ProjectSettings.model_validate(json.loads(settings_text))
        with code_context.project(_pack_root(root)):
            pack = code_context.pack_for(settings, strict=True)
            rows, changed = area_loads_from_pack(settings, pack)
    except (CodePackError, ValidationError, ValueError) as error:
        return _refusal(error)
    return {
        "id": pack.id,
        "name": pack.edition or pack.name,
        "areaLoads": [a.model_dump(mode="json", by_alias=True, exclude_none=True) for a in rows],
        "changed": changed,
        "fromPack": not changed,
    }


def codes_values(
    settings_text: str | None = None, root: str | None = None, table: str | None = None
) -> dict[str, Any]:
    """The Project Settings "Code values" page: the code pack the settings choose (unsaved
    edits included, ``settings_text``) with the project's overrides (``codeOverrides``):
    ``{id, name, missing, tables: [{name, overridden, generic}], overrides: [{path, packValue,
    value}], problems: [{path, message}], fallbacks: [{path, value, note}], rows}``, ``rows``
    the values of ``table`` (:func:`saengine.codes.overrides.browse`; none without a table)."""
    import json

    from saengine.codes import CodePackError
    from saengine.codes import context as code_context
    from saengine.codes.overrides import browse

    try:
        settings = json.loads(settings_text) if settings_text else {}
    except ValueError as error:
        return _refusal(error)
    if not isinstance(settings, dict):
        settings = {}
    try:
        pack = code_context.pack_for(settings, _pack_root(root))
    except CodePackError as error:
        return _refusal(error)
    from saengine.codes.overrides import humanize, ordered_tables, pack_value, words_of

    overridden = {o.table for o in pack.overrides}
    generic = {f.table for f in pack.fallbacks}
    # SL-1: by section, the structural tables first, each with its words.
    shown = ordered_tables([t for t in pack.tables() if t not in pack.broken])
    return {
        "id": pack.id,
        "name": pack.edition or pack.name,
        "missing": pack.missing,
        "tables": [
            {
                "name": t,
                "title": humanize(t),
                "section": section,
                "overridden": t in overridden,
                "generic": t in generic,
            }
            for t, section in shown
        ],
        # R1-16: each with its name in words, unit and clause, whatever table is shown.
        "overrides": [{**o.as_dict(), **words_of(pack, o.path)} for o in pack.overrides],
        # SL-3: a refused override with the pack's value that applies instead.
        "problems": [
            {"path": p, "message": m, "packValue": pack_value(pack, p)}
            for p, m in pack.override_problems
        ],
        "fallbacks": [f.as_dict() for f in pack.fallbacks],
        "rows": browse(pack, [table]) if table else [],
    }


def codes_new(
    pack_id: str,
    name: str,
    extends: str | None,
    scope: str = "user",
    dest: str | None = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Writes a new pack's skeleton (:func:`saengine.codes.template.new_pack`) into ``dest``,
    else the user's packs or the project's (``scope``): ``{path}`` of its folder."""
    from saengine.codes import registry
    from saengine.codes.template import TemplateError, new_pack

    base = _pack_root(root)
    if not dest:
        if scope == "project":
            if base is None:
                return _refusal(ValueError("a project pack needs the project folder"))
            dest = str(registry.project_packs_dir(base))
        else:
            dest = str(registry.user_packs_dir())
    try:
        folder = new_pack(dest, pack_id, name or pack_id, extends or None, project_root=base)
    except TemplateError as error:
        return _refusal(error)
    registry.clear_cache()
    return {"ok": True, "path": str(folder), "manifest": str(folder / "pack.json")}


def codes_install(
    path: str, scope: str = "user", root: str | None = None, replace: bool = False
) -> dict[str, Any]:
    """Copies a pack folder or .zip into the user's packs or the project's: its info.
    ``replace``: an installed package of the same id and scope is replaced (an update)."""
    from saengine.codes import CodePackError, registry

    base = _pack_root(root)
    try:
        info = registry.install(
            Path(path), "project" if scope == "project" else "user", base, bool(replace)
        )
    except (CodePackError, OSError) as error:
        return _refusal(error)
    return _pack_info(info, base)


def codes_validate(path: str, root: str | None = None) -> dict[str, Any]:
    """The pack in ``path`` resolved against the installed packs, with its problems and the
    authoring warnings of :func:`saengine.codes.template.validate_pack`."""
    from saengine.codes import registry

    base = _pack_root(root)
    from saengine.codes.template import validate_pack

    info = registry.validate(Path(path), base).model_dump(mode="json")
    try:
        report = validate_pack(Path(path), base).to_json()
    except (OSError, ValueError) as error:  # the authoring checks are extra: never a failure
        report = {"problems": [{"level": "warning", "message": _first_line(error)}]}
    seen = {p.get("message") for p in info.get("problems", [])}
    for problem in report.get("problems", []):
        if problem.get("message") not in seen:
            info.setdefault("problems", []).append(
                {"severity": problem.get("level", "warning"), "message": problem["message"]}
            )
    return info


def codes_trust(
    pack_id: str,
    trusted: bool,
    root: str | None = None,
    kind: str | None = None,
    what: str | None = None,
) -> dict[str, Any]:
    """Trusts (or stops trusting) the hooks of the package in force with this id and kind (a
    design code by default; a structure template's coded templates, round M5); with ``what``
    "lookup" (alpha 9 C26), the online hazard lookup services its pack names."""
    from saengine.codes import CodePackError, registry
    from saengine.codes.manifest import KINDS

    base = _pack_root(root)
    if what == "lookup":
        try:
            return _pack_info(registry.set_lookup_trusted(pack_id, bool(trusted), base), base)
        except CodePackError as error:
            return _refusal(error)
    try:
        info = registry.set_trusted(
            pack_id, bool(trusted), base, kind if kind in KINDS else "designCode"
        )
        return _pack_info(info, base)
    except CodePackError as error:
        return _refusal(error)


def codes_conformance(
    project_root: str | None = None, *, pack_id: str | None = None
) -> dict[str, Any]:
    """Run all 7 conformance checks on the active or selected code pack."""
    from saengine.codes import conformance
    from saengine.codes import context as code_context

    root = Path(project_root) if project_root else None
    settings_data: dict[str, Any] = {}
    if root:
        raw = _read_text(root / "02 Project Settings/project-settings.json")
        if raw:
            try:
                settings_data = json.loads(raw)
            except ValueError:
                settings_data = {}
    if pack_id:
        settings_data = {**settings_data, "codePack": pack_id}
    try:
        with code_context.project(root):
            pack = code_context.pack_for(settings_data, root)
            findings = conformance.check_pack(pack)
        errs = [f for f in findings if f.level == "error"]
        warns = [f for f in findings if f.level != "error"]
        return finite(
            {
                "packId": pack.id,
                "packName": pack.edition or pack.name,
                "ok": len(errs) == 0,
                "checks": list(conformance.CHECKS),
                "errorCount": len(errs),
                "warningCount": len(warns),
                "findings": [f.as_dict() for f in findings],
                "problems": [],
            }
        )
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "findings": [], "problems": [_first_line(error)]}


def codes_diff(pack_a: str, pack_b: str, *, project_root: str | None = None) -> dict[str, Any]:
    """Compare resolved tables of two code packs side by side."""
    from saengine.codes.template import diff_packs

    root = Path(project_root) if project_root else None
    try:
        diffs = diff_packs(pack_a, pack_b, root)
        rows = [
            {
                "path": d.path,
                "table": d.path.split(".", 1)[0],
                "kind": d.kind,
                "a": d.a,
                "b": d.b,
            }
            for d in diffs
        ]
        return finite(
            {
                "packA": pack_a,
                "packB": pack_b,
                "count": len(rows),
                "differences": rows,
                "problems": [],
            }
        )
    except Exception as error:  # noqa: BLE001
        return {
            "packA": pack_a,
            "packB": pack_b,
            "count": 0,
            "differences": [],
            "problems": [_first_line(error)],
        }


def actions_list(kind: str | None = None) -> list[dict[str, Any]]:
    """The catalogue of shared editing actions (``saengine.actions.list_actions``): each with
    ``name, summary, kind, writes, parts, params_schema, example``."""
    from saengine.actions import list_actions

    return [a.model_dump(mode="json") for a in list_actions(kind)]


def actions_run(
    project_root: str,
    steps: list[dict[str, Any]],
    overrides: dict[str, str] | None = None,
    write: bool = False,
    stop_on_error: bool = True,
) -> dict[str, Any]:
    """Runs a batch of actions on the project (``saengine.actions.run_actions``): ``{ok,
    results, changes, failed_step, written, cancelled, version}``; all or nothing per segment
    (the edits before a run step are written first and stay written: ``written``), ``changes``
    the changed part files' texts by path. ``overrides``: the editors' unsaved texts by path.
    A cancelled request (``actions/cancel``) stops before the next step and answers what was
    done."""
    from saengine.actions import run_actions

    result = run_actions(
        project_root, steps, overrides=overrides, write=write, stop_on_error=stop_on_error
    )
    return result.model_dump(mode="json")


def register(server: Any) -> None:
    """Adds the shared methods to the server."""
    # Here and not above: rpc.handlers takes the functions above from this file, and a program
    # that only calls those (the command line, Run All) must not load the server.
    from saengine.rpc.host import (
        _VERSIONS_WORKERS,
        _in_worker,
        _plain,
        _project_lock,
        _versions_worker,
    )

    # What the engine is working on, answered at once on the server's thread: the app's engine
    # watchdog tells a busy engine (it answers, with each job's note) from one that no longer
    # responds (B10-21 of usability walk 3).
    @server.feature("saengine/jobs")
    def _jobs(params: Any) -> dict[str, Any]:
        return {"jobs": jobs.running()}

    # Stop Waiting on Design Reinforcement: the engine stops the proposal at its next check
    # (R1-1 of re-walk 1: it ran 11 minutes on beside Run All after the page stopped waiting).
    @server.feature("saengine/cancelJobs")
    def _cancel_jobs(params: Any) -> dict[str, Any]:
        methods = _plain(params).get("methods") or []
        return {"cancelled": jobs.cancel([str(m) for m in methods])}

    @server.feature("saengine/info")
    def _info(params: Any) -> dict[str, Any]:
        return info()

    @server.feature("library/check")
    def _check_library(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return check_library(
            args["kind"], args["text"], args.get("materialsText"), args.get("settingsText")
        )

    @server.feature("library/limits")
    def _library_limits(params: Any) -> dict[str, Any]:
        return library_limits((_plain(params) or {}).get("kind"))

    @server.feature("hazard/offers")
    def _hazard_offers(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return hazard_offers(
            args.get("settingsText"),
            args.get("soilText"),
            args.get("root"),
            args.get("latitude"),
            args.get("longitude"),
        )

    @server.feature("hazard/lookup")
    @_in_worker
    def _hazard_lookup(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return hazard_lookup(
            args.get("settingsText"),
            str(args.get("provider") or ""),
            args.get("consent"),
            args.get("soilText"),
            args.get("root"),
            args.get("latitude"),
            args.get("longitude"),
        )

    # A project's archive can hold large result files: in a worker thread.
    @server.feature("project/exportArchive")
    @_in_worker
    def _export_archive(params: Any) -> dict[str, Any]:
        args = _plain(params)
        # Under the project's versions lock: the archive may copy the version history.
        with _project_lock(str(args["projectRoot"])):
            return project_export_archive(
                args["projectRoot"],
                args["outPath"],
                bool(args.get("includeResults")),
                bool(args.get("includeVersions")),
                args.get("includeExports") is not False,
                args.get("note"),
                args.get("saengineVersion"),
                args.get("program"),
            )

    @server.feature("project/inspectArchive")
    def _inspect_archive(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return project_inspect_archive(
            args["path"], args.get("currentVersion"), args.get("verify") is not False
        )

    @server.feature("project/importArchive")
    @_in_worker
    def _import_archive(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return project_import_archive(
            args["path"],
            args["destParent"],
            args.get("name"),
            bool(args.get("overwrite")),
            args.get("currentVersion"),
            args.get("migrate") is not False,
        )

    @server.feature("versions/status")
    @_versions_worker
    def _versions_status(args: dict[str, Any]) -> dict[str, Any]:
        return versions_status(args["projectRoot"])

    @server.feature("versions/list")
    @_versions_worker
    def _versions_list(args: dict[str, Any]) -> dict[str, Any]:
        return versions_list(args["projectRoot"], args.get("limit") or 200)

    @server.feature("versions/save")
    @_versions_worker
    def _versions_save(args: dict[str, Any]) -> dict[str, Any]:
        return versions_save(
            args["projectRoot"],
            args["message"],
            args.get("author"),
            bool(args.get("issued")),
            args.get("label"),
        )

    @server.feature("versions/diff")
    @_versions_worker
    def _versions_diff(args: dict[str, Any]) -> dict[str, Any]:
        # Not "from": pygls turns params into named tuples, which rename Python keywords.
        return versions_diff(args["projectRoot"], args.get("fromVersion"), args.get("toVersion"))

    @server.feature("versions/restore")
    @_versions_worker
    def _versions_restore(args: dict[str, Any]) -> dict[str, Any]:
        return versions_restore(
            args["projectRoot"],
            args["version"],
            args.get("parts"),
            args.get("author"),
            args.get("commit") is not False,
            args.get("ownParts"),
        )

    @server.feature("versions/markIssued")
    @_versions_worker
    def _versions_mark_issued(args: dict[str, Any]) -> dict[str, Any]:
        return versions_mark_issued(
            args["projectRoot"], args["version"], args["label"], args.get("author")
        )

    # Shared projects (saengine.project.share): under the project's versions lock, since a
    # sync saves and merges versions.
    @server.feature("share/status")
    @_versions_worker
    def _share_status(args: dict[str, Any]) -> dict[str, Any]:
        return share_status(args["projectRoot"], args.get("user"), args.get("fetch") is not False)

    @server.feature("share/connect")
    @_versions_worker
    def _share_connect(args: dict[str, Any]) -> dict[str, Any]:
        return share_connect(args["projectRoot"], args["location"], args.get("author"))

    @server.feature("share/disconnect")
    @_versions_worker
    def _share_disconnect(args: dict[str, Any]) -> dict[str, Any]:
        return share_disconnect(args["projectRoot"])

    @server.feature("share/join")
    async def _share_join(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return await asyncio.get_running_loop().run_in_executor(
            _VERSIONS_WORKERS, share_join, args["location"], args["target"]
        )

    @server.feature("share/sync")
    @_versions_worker
    def _share_sync(args: dict[str, Any]) -> dict[str, Any]:
        return share_sync(
            args["projectRoot"], args.get("author"), args.get("resolutions"), args.get("user")
        )

    @server.feature("share/lock")
    @_versions_worker
    def _share_lock(args: dict[str, Any]) -> dict[str, Any]:
        return share_lock(args["projectRoot"], args["part"], args.get("user"), args.get("note"))

    @server.feature("share/unlock")
    @_versions_worker
    def _share_unlock(args: dict[str, Any]) -> dict[str, Any]:
        return share_unlock(
            args["projectRoot"], args["part"], args.get("user"), args.get("force") is True
        )

    @server.feature("share/heartbeat")
    @_versions_worker
    def _share_heartbeat(args: dict[str, Any]) -> dict[str, Any]:
        return share_heartbeat(
            args["projectRoot"], args.get("user"), args.get("part"), args.get("leaving") is True
        )

    # Code packs (Project Settings' Design code, the Code Packs page).
    @server.feature("codes/list")
    def _codes_list(params: Any) -> list[dict[str, Any]]:
        args = _plain(params)
        return codes_list(args.get("root"), args.get("kind"))

    @server.feature("codes/templates")
    def _codes_templates(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_templates(args.get("kind") or "buildingTemplate", args.get("root"))

    @server.feature("codes/checkTemplate")
    @_in_worker
    def _codes_check_template(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_check_template(args["path"], args.get("author") or "")

    @server.feature("codes/remove")
    @_in_worker
    def _codes_remove(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_remove(
            args["id"], args.get("scope") or "user", args.get("kind"), args.get("root")
        )

    @server.feature("codes/show")
    def _codes_show(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_show(args["id"], args.get("root"))

    @server.feature("codes/choices")
    def _codes_choices(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_choices(args["id"], args.get("root"))

    @server.feature("codes/combinations")
    def _codes_combinations(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_combinations(args["settingsText"], args.get("root"))

    @server.feature("codes/areaLoads")
    def _codes_area_loads(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_area_loads(args["settingsText"], args.get("root"))

    @server.feature("codes/settingsForPack")
    def _codes_settings_for_pack(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_settings_for_pack(args["settings"], args["id"], args.get("root"))

    @server.feature("codes/values")
    def _codes_values(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_values(args.get("settingsText"), args.get("root"), args.get("table"))

    @server.feature("codes/new")
    def _codes_new(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_new(
            args["id"],
            args.get("name") or "",
            args.get("extends"),
            args.get("scope") or "user",
            args.get("dest"),
            args.get("root"),
        )

    @server.feature("codes/install")
    @_in_worker
    def _codes_install(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_install(
            args["path"],
            args.get("scope") or "user",
            args.get("root"),
            args.get("replace") is True,
        )

    @server.feature("codes/validate")
    def _codes_validate(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_validate(args["path"], args.get("root"))

    @server.feature("codes/trust")
    def _codes_trust(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_trust(
            args["id"],
            bool(args.get("trusted")),
            args.get("root"),
            args.get("kind"),
            args.get("what"),  # Alpha 9 C26: "lookup" trusts the pack's hazard services
        )

    @server.feature("codes/codedGeometry")
    @_in_worker
    def _codes_coded_geometry(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_coded_geometry(
            args["package"],
            args["file"],
            args.get("values"),
            args.get("root"),
            args.get("memberType"),
        )

    @server.feature("codes/conformance")
    def _codes_conformance(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_conformance(args.get("projectRoot"), pack_id=args.get("packId"))

    @server.feature("codes/diff")
    @_in_worker
    def _codes_diff(params: Any) -> dict[str, Any]:
        args = _plain(params)
        return codes_diff(args["packA"], args["packB"], project_root=args.get("projectRoot"))

    _register_features(server)


def _register_features(server: Any) -> None:
    """The ribbon buttons' features (saengine.features): their inputs and runs."""
    from saengine import features
    from saengine.rpc.host import _in_worker, _plain, _versions_worker

    # The shared editing actions (saengine.actions): a batch runs under the project's versions
    # lock, so it never interleaves with a save, a restore or another batch on the project.
    @server.feature("actions/list")
    def _actions_list(params: Any) -> list[dict[str, Any]]:
        args = _plain(params) or {}
        return actions_list(args.get("kind"))

    # Stop for a batch in progress (the chat's Stop, the progress notification's Cancel): it
    # stops before its next step, a Run All at its next step boundary, and answers what was done
    # (``cancelled``). Answered at once on the server's thread.
    @server.feature("actions/cancel")
    def _actions_cancel(params: Any) -> dict[str, Any]:
        return {"cancelled": jobs.cancel(["actions/run"])}

    @server.feature("actions/run")
    @_versions_worker
    def _actions_run(args: dict[str, Any]) -> dict[str, Any]:
        return actions_run(
            args["projectRoot"],
            args.get("steps") or [],
            args.get("overrides"),
            bool(args.get("write")),
            args.get("stopOnError") is not False,
        )

    @server.feature("features/list")
    def _features_list(params: Any) -> list[dict[str, Any]]:
        return features.describe()

    @server.feature("features/run")
    def _features_run(params: Any) -> dict[str, Any]:
        args = _plain(params) or {}
        return features.run(
            str(args.get("id") or ""), args.get("projectRoot"), args.get("values") or {}
        )

    @server.feature("features/context")
    @_in_worker
    def _features_context(params: Any) -> dict[str, Any]:
        """The inputs the open model knows (the selected member's section, forces, id)."""
        from saengine.features.bindings import bind

        args = _plain(params) or {}
        return bind(
            str(args.get("id") or ""), args.get("projectRoot"), args.get("selection") or None
        )

    @server.feature("features/locate")
    def _features_locate(params: Any) -> dict[str, Any] | None:
        """The first of some words that is a member of the floor plan ({group, id})."""
        from saengine.features.bindings import locate

        args = _plain(params) or {}
        return locate(args.get("projectRoot"), [str(i) for i in args.get("ids") or []])
