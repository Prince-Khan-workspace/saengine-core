# Working in SAEngine Core

This repository is one program of the SAEngine suite. It holds the shared Python of the suite: units, project files, code packs, structural calculations, the project store and the JSON-RPC host, with the
history of those files exported from
[saengine](https://github.com/Prince-Khan-workspace/saengine) (commit `ccb5a3b5a750d337a63dd00a7a83535201b98d06`) by
`scripts/split/export.py`.

## The branches

- **`source`** is the generated export: never edit it here. Changes to exported files are made in
  `saengine` and arrive here with the next export; the exported tree keeps that repository's
  layout.
- **`main`** merges `source` and adds this repository's own files: the README status, this file,
  CONTRIBUTING.md, `suite.lock.json` (the core and shell commits this program builds with) and
  the CI workflow.

## The rules

- A program imports the shared core and itself, never another program; the shared core imports no
  program (docs/app-split-plan.md, section 6, in `saengine`).
- A program writes only its own parts in a project, and the single values its
  `programs/core/program.json` names under `mayEdit`; the store and engine refuse the rest.
- The project files and the package versions are pinned in `suite.lock.json`; a new version of
  core or shell is taken by changing the pin in a commit on `main`.

## Checks

```console
python scripts/ci/check_imports.py
python -m compileall -q python/src/saengine
```

