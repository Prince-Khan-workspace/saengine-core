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
    "actions": "hub",
    "ai": "hub",
    "automation": "hub",
    "office": "hub",
    "pipeline": "hub",
    "rpc": SHARED,  # the server and the methods every program has
    "rpc.programs.soil": "soil",
    # The other programs' methods, together until each has a file of its own in rpc/programs.
    "rpc.programs.rest": "hub",
    "rpc.handlers": "hub",
    "rpc.office": "hub",
    "rpc.u3_handlers": "hub",
    "rpc.u6d_handlers": "hub",
    "rpc.u6e_handlers": "hub",
    "gis": "soil",
    "soil": "soil",
    "bim": "bim",
    "importers": "bim",
    "environment": "hvac",
    "hvac": "hvac",
    "plumbing": "plumbing",
    "electrical": "electrical",
    "fire": "fire",
    "mep": "coordination",
    "fem": "fem",
    "special": "fem",
    "substructure": "substructure",
    "boq": "boq",
    "drawings": "drawings",
    "exporters": "drawings",
    "fabrication": "drawings",
    "report": "drawings",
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
    "features.design_results": "fem",
    "features.story_results": "fem",
    "features.table_results": "fem",
    "features.foundations_": "substructure",
    "features.materials_": "libraries",
    "features.objects_": "libraries",
    "features.mep_": "coordination",
    "features.mep_drainage_": "plumbing",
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
    "features.mep_power_systems_": "electrical",
    "features.mep_fire": "fire",
    "features.mep_fire_": "fire",
    "features.mep_smoke_": "fire",
    "features.mep_sprinkler": "fire",
    "features.overview_": "hub",
    "features.plan_": "floorplan",
    "features.settings_": "codes",
    "features.soil": "soil",
    "features.soil_": "soil",
    "features.studies_": "fem",
    "features.studies_common": SHARED,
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
    return found - {name}


def wrong_way(package: Path = PACKAGE) -> set[str]:
    """Every import that breaks the rule, as "source -> target"."""
    files = sorted(package.rglob("*.py"))
    modules = {module_name(f, package) for f in files}
    found = set()
    for file in files:
        source = module_name(file, package)
        source_owner = owner(source)
        for target in imports_of(file, package, modules):
            if target in modules and not allowed(source_owner, owner(target)):
                found.add(f"{source} -> {target}")
    return found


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
