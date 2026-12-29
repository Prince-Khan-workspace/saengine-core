"""The import rule of the suite split (docs/app-split-plan.md): one program never imports another.

    python scripts/ci/check_imports.py            # fail on an import that is not in the baseline
    python scripts/ci/check_imports.py --update   # drop repaired imports from the baseline
    python scripts/ci/check_imports.py --summary  # what is left, by program

Every module of ``python/src/saengine`` belongs to the shared core, to one program, or to the tools
(command line and verification, which may import anything). Shared code imports only shared code; a
program imports shared code and itself. Imports inside functions count too.

``import-baseline.json`` lists the wrong-way imports that existed when the rule started, as
"importing module -> imported module". A new one fails. A repaired one that is still listed fails
too, so the list can only get shorter. ``--accept-new`` also writes new imports to the list: only
for a file that was moved or renamed, never to let new work through.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "python" / "src" / "saengine"
BASELINE = Path(__file__).with_name("import-baseline.json")

SHARED = "shared"
TOOLS = "tools"

#: Module prefix (below ``saengine``) -> owner. The longest prefix wins; a name matches a whole
#: module name, or the start of one where it ends in "_".
OWNERS = {
    "": SHARED,  # saengine/__init__.py
    "codes": SHARED,
    "design": SHARED,
    "geo": SHARED,
    "ground": SHARED,
    "i18n": SHARED,
    "jobs": SHARED,
    "jsonable": SHARED,
    "library": SHARED,
    "project": SHARED,
    "services": SHARED,
    "store": SHARED,
    "structural": SHARED,
    "units": SHARED,
    "api": TOOLS,
    "cli": TOOLS,
    "verification": TOOLS,
    "actions": SHARED,  # the editing actions; each engine has those of its own parts
    "actions.catalogue.run": "hub",
    "actions.catalogue.run_fem": "fem",
    "ai": "hub",
    "automation": "hub",
    "office": "hub",
    "pipeline": SHARED,  # the part statuses, the design run and what the drawings detail with
    "pipeline.drawings": "drawings",
    "pipeline.exports": "hub",
    "pipeline.hub": "hub",
    "pipeline.run_all": "hub",
    "rpc": SHARED,  # the server and the methods every program has
    "rpc.programs.soil": "soil",
    "rpc.programs.codes": "codes",
    "rpc.programs.libraries": "libraries",
    "rpc.programs.floorplan": "floorplan",
    "rpc.programs.bim": "bim",
    "rpc.programs.fem": "fem",
    "rpc.programs.substructure": "substructure",
    "rpc.programs.boq": "boq",
    "rpc.programs.drawings": "drawings",
    "rpc.programs.plumbing": "plumbing",
    "rpc.programs.hvac": "hvac",
    "rpc.programs.electrical": "electrical",
    "rpc.programs.fire": "fire",
    "rpc.programs.coordination": "coordination",
    # What belongs to no one program (Run All, automation, new projects), and every function under
    # its old name: only the single app has these.
    "rpc.programs.rest": "hub",
    "rpc.handlers": "hub",
    "rpc.office": "hub",
    "rpc.u3_handlers": "hub",
    "rpc.u6d_handlers": "hub",
    "rpc.u6e_handlers": "hub",
    "soil": "soil",
    "report": "drawings",
    # Calculations that more than one program needs: shared where they are. The modules that only
    # one program uses are named below their package.
    "bim": SHARED,
    "boq": SHARED,
    "boq.construction_schedule": "boq",
    "boq.phasing": "boq",
    "boq.workbook": "boq",
    "drawings": SHARED,  # the 3D reinforcement cages
    "drawings.automation": "drawings",
    "drawings.sheets": "drawings",
    "electrical": SHARED,
    "environment": SHARED,
    "exporters": SHARED,
    "exporters.cis2": "drawings",
    "exporters.exchange": "drawings",
    "exporters.f2k": "drawings",
    "exporters.s2k": "drawings",
    "exporters.sdnf": "drawings",
    "exporters.std": "drawings",
    "fabrication": SHARED,
    "fabrication.bvbs": "drawings",
    "fabrication.export": "drawings",
    "fem": SHARED,
    "fem.cost_optimisation": "fem",
    "fem.cutting_patterns": "fem",
    "fem.existing_masonry": "fem",
    "fem.record_search": "fem",
    "fem.shoring": "fem",
    "fem.steel_sizing": "fem",
    "fire": SHARED,
    "fire.summary": "fire",
    "gis": SHARED,
    "hvac": SHARED,
    "hvac.routing": "hvac",
    "importers": SHARED,  # the neutral model; each program's reader is 3D BIM's
    "importers.etabs": "bim",
    "importers.project": "bim",
    "importers.safe": "bim",
    "importers.sap2000": "bim",
    "importers.staad": "bim",
    "mep": SHARED,
    "mep.fabrication": "coordination",
    "mep.ids": "coordination",
    "plumbing": SHARED,
    "special": SHARED,
    "substructure": SHARED,
    "substructure.footing": "substructure",
    # The ribbon's functions, by file name.
    "features": SHARED,
    "features._soil_": "soil",
    "features.architecture": "floorplan",
    "features.architecture_": "floorplan",
    "features.bim_": "bim",
    "features.boq_": "boq",
    "features.documents_": "drawings",
    "features.export": SHARED,  # writes the registry itself
    "features.exports_": "drawings",
    "features.fem_": "fem",
    "features.design_results": SHARED,  # reads the design run's checks
    "features.fem_common": SHARED,
    "features.story_results": "fem",
    "features.table_results": "fem",
    "features.foundations_": "substructure",
    "features.materials_": "libraries",
    "features.objects_": "libraries",
    "features.mep_": "coordination",
    "features.mep_containment_batch": "electrical",
    "features.mep_drainage_": "plumbing",
    "features.mep_equipment": "hvac",
    "features.mep_fixtures": "plumbing",
    "features.mep_plumbing": "plumbing",
    "features.mep_plumbing_": "plumbing",
    "features.mep_ducts": "hvac",
    "features.mep_hvac": "hvac",
    "features.mep_hvac_": "hvac",
    "features.mep_electrical": "electrical",
    "features.mep_electrical_": "electrical",
    "features.mep_lighting": "electrical",
    "features.mep_low_voltage_": "electrical",
    "features.mep_power_fire": "electrical",
    "features.mep_power_systems_": "electrical",
    "features.mep_remaining_a": "plumbing",
    "features.mep_remaining_b": "plumbing",
    "features.mep_fire": "fire",
    "features.mep_fire_": "fire",
    "features.mep_smoke_": "fire",
    "features.mep_sprinkler": "fire",
    "features.overview_": "hub",
    "features.plan_": "floorplan",
    "features.plan_common": SHARED,
    "features.settings_": "codes",
    "features.soil": "soil",
    "features.soil_": "soil",
    "features.studies_": "fem",
    "features.studies_common": SHARED,
    "features.studies_environment": "hvac",
    "features.studies_site": "soil",
}


class UnknownModule(ValueError):
    """A module that no entry of OWNERS covers."""


def owner(module: str) -> str:
    """The program (or ``shared``/``tools``) that ``module`` (a name below saengine) belongs to."""
    best = None
    for prefix in OWNERS:
        if prefix.endswith("_"):
            hit = module.startswith(prefix)
        else:
            hit = module == prefix or (prefix != "" and module.startswith(prefix + "."))
        if hit and (best is None or len(prefix) > len(best)):
            best = prefix
    if best is None:
        raise UnknownModule(module)
    return OWNERS[best]


def allowed(source: str, target: str) -> bool:
    """Whether a module of owner ``source`` may import one of owner ``target``."""
    return source == TOOLS or target in (SHARED, source)


def module_name(path: Path, package: Path) -> str:
    parts = list(path.relative_to(package).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imports_of(path: Path, package: Path, modules: set[str]) -> set[str]:
    """The modules below ``saengine`` that a file imports, anywhere in it."""
    name = module_name(path, package)
    here = name.split(".") if name else []
    if path.stem != "__init__":
        here = here[:-1]
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("saengine."):
                    found.add(alias.name.removeprefix("saengine."))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = here[: len(here) - node.level + 1]
                base = base + (node.module.split(".") if node.module else [])
            elif node.module == "saengine" or (node.module or "").startswith("saengine."):
                base = node.module.split(".")[1:]
            else:
                continue
            for alias in node.names:
                # "from saengine.rpc import jobs" imports the module jobs; "from saengine.units
                # import mm" a name of the module units.
                full = ".".join([*base, alias.name])
                found.add(full if full in modules else ".".join(base))
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            # import_module("saengine.a") and __import__("saengine.a").
            called = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
            text = node.args[0].value
            if called in ("import_module", "__import__") and str(text).startswith("saengine."):
                found.add(text.removeprefix("saengine."))
    return found - {name}


#: Allowed: the package gives Run All's names on first use, and only the single app, which has the
#: module, asks for them.
ONLY_ON_REQUEST = {"pipeline -> pipeline.run_all"}


def wrong_way(package: Path = PACKAGE) -> set[str]:
    """Every import that breaks the rule, as "source -> target"."""
    files = sorted(package.rglob("*.py"))
    modules = {module_name(f, package) for f in files}
    found = set()
    for file in files:
        source = module_name(file, package)
        source_owner = owner(source)
        for target in imports_of(file, package, modules):
            if target not in modules:
                continue
            # Importing a.b runs a/__init__.py too.
            parts = target.split(".")
            for name in (target, *(".".join(parts[:n]) for n in range(1, len(parts)))):
                if name in modules and not allowed(source_owner, owner(name)):
                    found.add(f"{source} -> {name}")
                    break
    return found - ONLY_ON_REQUEST


def summary(edges: set[str]) -> str:
    count = Counter(tuple(owner(end) for end in edge.split(" -> ")) for edge in edges)
    lines = [f"{a:>13} -> {b:<13} {n:4}" for (a, b), n in count.most_common()]
    return "\n".join([*lines, f"{len(edges)} wrong-way imports"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true", help="drop repaired imports")
    parser.add_argument("--accept-new", action="store_true", help="also list new ones (moves only)")
    parser.add_argument("--summary", action="store_true", help="what is left, by program")
    args = parser.parse_args(argv)

    try:
        current = wrong_way()
    except UnknownModule as error:
        print(f"saengine.{error} belongs to no program: add it to OWNERS in {Path(__file__).name}.")
        return 1
    listed = set(json.loads(BASELINE.read_text(encoding="utf-8"))) if BASELINE.exists() else set()
    new, repaired = current - listed, listed - current
    if args.update or args.accept_new:
        keep = current if args.accept_new else current & listed
        BASELINE.write_text(json.dumps(sorted(keep), indent=1) + "\n", encoding="utf-8")
        repaired = set()
        new = current - keep
    if args.summary:
        print(summary(current))
    if new:
        print("New imports from one program into another (docs/app-split-plan.md, section 6):")
        print("\n".join(f"  {edge}" for edge in sorted(new)))
        print("Move the shared part into the core, or read the result from the project.")
    if repaired:
        print("Repaired, still in the baseline (run scripts/ci/check_imports.py --update):")
        print("\n".join(f"  {edge}" for edge in sorted(repaired)))
    if new or repaired:
        return 1
    print(f"Import rule kept; {len(current)} old wrong-way imports left.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
