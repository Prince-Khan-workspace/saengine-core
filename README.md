# SAEngine Core

The shared Python library that the Hub and the 14 programs build with. It gives them the project file models, units, code packs, section properties, project archive and versions, and is planned to hold the project store and the structural calculations that more than one program needs. It has no window of its own, and each program names the exact released version it uses.

> **Status: first export, 0.1.0.** This repository holds the shared Python of the suite: units, project files, code packs, structural calculations, the project store and the JSON-RPC host; the history of its files comes from [saengine](https://github.com/Prince-Khan-workspace/saengine), at commit `ccb5a3b5a750`. Exported files are edited there and arrive here with the next export; this repository's own files are described in [AGENTS.md](AGENTS.md).

## What the code already does

These exist in the single app today.

- Stores and computes in SI, and converts values to US customary units where they are printed or typed if the project asks for it. ([units.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/units.py))
- Finds code packs in the built-in, user and project folders, merges a pack with the one it extends, and lists a faulty pack with its problems. ([registry.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/codes/registry.py))
- Holds 52 built-in design code packs as JSON tables, with BNBC 2020 as the default. Many are short packs that extend another one, and some list values still to be checked before design. ([packs](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/codes/packs))
- Generates the JSON Schemas and default file contents that the editors use from the Python models of the project's part files. ([export.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/library/export.py))
- Computes area, moments of inertia and torsion constant of object profiles from their dimensions, and keeps the answers in a cache. ([sections.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/library/sections.py))
- Checks materials, objects, floor plan and member load values against one rule file that blocks impossible values and warns about unusual ones. ([guardrails.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/library/guardrails.py))
- Keeps a project's version history in a git repository inside the project folder: save, compare, restore and mark as issued. ([versions.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/project/versions.py))
- Syncs a project's versions through an office folder or a self-hosted git server; a shared folder also carries part locks and presence. ([share.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/project/share.py))
- Writes, checks and unpacks a whole project as one .civil archive with a manifest and checksums. ([archive.py](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/project/archive.py))

## Project files

**Edits or publishes**

- No project part of its own: each part file is edited by the program that owns it
- Planned: every project file write goes through the project store, on behalf of the program that owns the part
- The version history in the project's .git folder, and .civil archives
- For developers: the JSON Schemas, defaults and guardrail limits that [SAEngine Shell](https://github.com/Prince-Khan-workspace/saengine-shell) and the programs use

## The work, in order

1. Split library: keep the file models and common geometry here, and assign the modules that serve one program to that program.
2. Bring in the calculations and tables that several programs use, with their tests, and repair what is left of the 63 imports from shared code into programs. The import check already fails on a new one.
3. Decide where the command line, the Python API and the verification cases go; the import check treats them as tools outside the programs.
4. Write the project store: one writer per open project, a revision for every save, a change notice to the other programs, and a format version in each file.
5. Define schemas for the results that programs publish to each other.
6. Move the code here with its file history, set up its tests and publish a first numbered release.
7. Build the Hub and Soil against that release before the other programs move.

## Done when

- [ ] The import check finds no import from the core into any program.
- [ ] The core installs and its tests pass without any program's code present.
- [ ] Two processes edit one project through the store and no edit is lost.
- [ ] Existing projects open and save unchanged, and an older reader opens a newer file read-only.

## What has to be untangled first

63 imports in the shared code reach into a program today.

| With | Imports | Repair |
| --- | ---: | --- |
| [SAEngine FEM](https://github.com/Prince-Khan-workspace/saengine-fem) | 30 | Move the shared calculations of the fem and design packages into the core: section strength, detailing rules, member limits, loads, combinations and spectral hazard. The building generator and the settings model are the main users. |
| [SAEngine Soil](https://github.com/Prince-Khan-workspace/saengine-soil) | 9 | Move the site class, coordinate system, plot and planning modules that the settings, massing, IFC and new project code use into the core; read soil results from the soil report file. |
| [SAEngine BOQ](https://github.com/Prince-Khan-workspace/saengine-boq) | 4 | Two are in project.phasing, which moves to 3D BIM, with its bill pricing going to BOQ. Move the rate and carbon factor models that library.check and library.export need into the core. |
| [SAEngine Drawings](https://github.com/Prince-Khan-workspace/saengine-drawings) | 4 | Move the clause lookup, the worksheet definitions and the analytical model builder into the core. Give the IFC writer the fabrication parts as data, so that it no longer imports the fabrication model. |
| [SAEngine Coordination](https://github.com/Prince-Khan-workspace/saengine-coordination) | 3 | Move the storey use table (mep.uses) into the core, and let the IFC export read published MEP loads and systems. |
| [SAEngine HVAC](https://github.com/Prince-Khan-workspace/saengine-hvac) | 3 | Move the construction and HVAC tables that library.mep reads into the core; let the IFC export read published plant results. |
| [SAEngine Hub](https://github.com/Prince-Khan-workspace/saengine-hub) | 3 | Move the project part list (pipeline.project), the floor plan helpers and the reading of design results into the core. |
| [SAEngine Electrical](https://github.com/Prince-Khan-workspace/saengine-electrical) | 2 | Move the electrical tables into the core; let the IFC export read a published electrical result. |
| [SAEngine Plumbing](https://github.com/Prince-Khan-workspace/saengine-plumbing) | 2 | Move the plumbing tables into the core; let the IFC export read a published plumbing result. |
| [SAEngine 3D BIM](https://github.com/Prince-Khan-workspace/saengine-bim) | 1 | Move the JSON text helper that library.generator takes from importers.common into the core. |
| [SAEngine Fire](https://github.com/Prince-Khan-workspace/saengine-fire) | 1 | Move the fire hazard labels that library.mep reads into the core. |
| [SAEngine Substructure](https://github.com/Prince-Khan-workspace/saengine-substructure) | 1 | Move the step that hands older footings over to the substructure file out of project.archive, or into the core as a file migration. |

<details>
<summary>Code that moves in</summary>

| Path in the single app | What |
| --- | --- |
| [`python/src/saengine/units.py`](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/units.py) | Unit kinds, conversion and display units |
| [`python/src/saengine/codes`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/codes) | Code pack tables, registry, validation, trust and the built-in packs, with one building template and one structure template |
| [`python/src/saengine/library`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/library) | The part file models, guardrails, sections, building generator and schema export; the modules that serve only Libraries, Floor Plan or 3D BIM go to those programs |
| [`python/src/saengine/project`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/project) | Archive, versions, differences, sharing and new project creation; phasing.py goes to 3D BIM |
| [`python/src/saengine/i18n`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/i18n) | The language of reports and drawings, English or Bangla |
| [`python/src/saengine/features/__init__.py`](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/features/__init__.py) | The registry that describes and runs the ribbon's functions; the functions themselves go to their programs |
| `python/src/saengine/features/bindings.py` | Filling a tool's inputs from the open project, with the source of each value |
| `python/src/saengine/features/part_files.py` | The check that a part file is still valid after a ribbon tool has written it |
| [`python/src/saengine/pipeline/project.py`](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/pipeline/project.py) | The project part list and file access; the import check counts it as Hub code today, but shared code needs it |
| [`python/src/saengine/rpc/jobs.py`](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/rpc/jobs.py) | The job notes that FEM code also uses |
| [`python/src/saengine/design`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/design) | Only the structural calculations that several programs need; the rest goes to FEM, which the import check names as owner |
| [`python/src/saengine/fem`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/fem) | Only the load, combination and hazard calculations that several programs need; the rest goes to FEM, which the import check names as owner |
| [`python/src/saengine/soil`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/soil) | Only the soil profile, site class, bearing, settlement and pile functions that other programs call; the rest goes to Soil |
| [`python/src/saengine/gis`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/gis) | Only the coordinate systems, towns, hazard lookup, plot geometry and terrain model that other programs call; the rest goes to Soil |
| [`python/src/saengine/mep`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/mep) | Only the code pack access, room, routing, geometry and storey use helpers, the equipment load distribution, the system analysis used by the IFC export and the BCF files; the rest goes to Coordination |
| [`python/src/saengine/plumbing`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/plumbing) | Only the building reader, occupancy tables, tank design and pipe network solver that other programs use; the rest goes to Plumbing |
| [`python/src/saengine/electrical`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/electrical) | Only the reader of beam depths and slab thicknesses, the storey area function and the tables that shared code needs; the rest goes to Electrical |
| [`python/src/saengine/environment`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/environment) | Only the solar position, daylight and road noise calculations that Floor Plan also uses; the rest goes to HVAC |
| [`python/src/saengine/report/clauses.py`](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/report/clauses.py) | The clause reference helper used by several programs |
| [`python/src/saengine/drawings`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/drawings) | Only the bar shape, hook, lap and detailing rules that several programs use; the rest goes to Drawings |
| [`python/src/saengine/importers`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/importers) | Only the neutral exchange model and the shared unit and project builder code; the readers go to 3D BIM |
| [`python/src/saengine/exporters/analytical.py`](https://github.com/Prince-Khan-workspace/saengine/blob/beta/python/src/saengine/exporters/analytical.py) | The analytical model builder, which the IFC export also uses |
| [`python/src/saengine/boq`](https://github.com/Prince-Khan-workspace/saengine/tree/beta/python/src/saengine/boq) | Only the rate and carbon factor models and the piece and quantity helpers that several programs use; the rest goes to BOQ |

</details>

## Not here

- The desktop shell, ribbon and viewers: in [SAEngine Shell](https://github.com/Prince-Khan-workspace/saengine-shell)
- Project launcher, part status and Run All: in [SAEngine Hub](https://github.com/Prince-Khan-workspace/saengine-hub)
- The settings editor for codes, loads and hazard: in [SAEngine Codes](https://github.com/Prince-Khan-workspace/saengine-codes)
- The materials, objects and section designer screens: in [SAEngine Libraries](https://github.com/Prince-Khan-workspace/saengine-libraries)
- Running the analysis and the member design screens: in [SAEngine FEM](https://github.com/Prince-Khan-workspace/saengine-fem)

## The suite

| | |
| --- | --- |
| Shared | **Core** · [Shell](https://github.com/Prince-Khan-workspace/saengine-shell) |
| Hub | [Hub](https://github.com/Prince-Khan-workspace/saengine-hub) |
| Setup | [Soil](https://github.com/Prince-Khan-workspace/saengine-soil) · [Codes](https://github.com/Prince-Khan-workspace/saengine-codes) · [Libraries](https://github.com/Prince-Khan-workspace/saengine-libraries) |
| Modeling | [Floor Plan](https://github.com/Prince-Khan-workspace/saengine-floorplan) · [3D BIM](https://github.com/Prince-Khan-workspace/saengine-bim) |
| MEP | [Plumbing](https://github.com/Prince-Khan-workspace/saengine-plumbing) · [HVAC](https://github.com/Prince-Khan-workspace/saengine-hvac) · [Electrical](https://github.com/Prince-Khan-workspace/saengine-electrical) · [Fire](https://github.com/Prince-Khan-workspace/saengine-fire) · [Coordination](https://github.com/Prince-Khan-workspace/saengine-coordination) |
| Analysis | [FEM](https://github.com/Prince-Khan-workspace/saengine-fem) · [Substructure](https://github.com/Prince-Khan-workspace/saengine-substructure) |
| Deliverables | [BOQ](https://github.com/Prince-Khan-workspace/saengine-boq) · [Drawings](https://github.com/Prince-Khan-workspace/saengine-drawings) |

The programs install and run separately. They work on the same project folder.

## Licence

AGPL-3.0. See [LICENSE](LICENSE).
