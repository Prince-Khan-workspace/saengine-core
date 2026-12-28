# The project store

Every program of the suite that opens a project saves through its **project store**. It is the only
writer of the project's part files, so two programs can work on one project without overwriting each
other. The files stay the JSON files they were.

Code: `python/src/saengine/store` (standard library only), and for the workbench
`platform/saengine/common/projectStore.ts` and `node/projectStoreService.ts`.

## What it promises

- **Nobody's save is lost.** A save says what each file held when the change was made. If the file is
  different by now, the save is refused (`conflict`) and nothing is written. This is a comparison of
  content, so an edit that keeps the file's length and time is noticed too.
- **All or nothing.** Files saved together are all saved, or none is. A save cut off by a crash is
  finished when the project is next opened. If a file was edited by hand in between, that edit stays
  and the unfinished content is kept beside it as `<name> (not saved <time>)`.
- **An unedited file is never rewritten.** Saving the same content writes nothing.
- **A newer format is read-only.** A program that meets a file in a format newer than it knows may
  read it. The store refuses its saves of that file (`newer-format`).
- **Everyone is told.** The programs that have the project open hear of each save: which files, their
  new revisions, and which program made it. A change made without the store (by hand, an older
  SAEngine, a sync client) is noticed within about a second and announced with no program named.

## How it works

The first program to open a project starts `python -m saengine.store <project>` as a process of its
own, so it outlives that program. It ends 3 seconds after the last program has closed the project.

It holds an operating system lock on `project-store.saengine-tmp` in the project folder. The system
frees the lock when the process ends, however it ends. The lock also holds between computers on a
Windows network folder: a second computer is told where the project is open. The file says how the
service is reached (a port on this computer and a token). Files with this ending are left out of
versions, sharing and archives.

If the service is killed, the programs that were connected start another and repeat what was
unanswered. A single save by a program that does not keep the project open (the command line) goes
through the service when there is one, else straight to the files under the same lock.

### Messages

One JSON object per line over the local connection.

| Request | Parameters | Answer |
| --- | --- | --- |
| `hello` | `protocol`, `token`, `root`, `program`, `formats` (newest format known, by name) | state of every part file |
| `read` | `path` | content and state |
| `save` | `changes`: `path`, `base`, and `text`, `base64` or `deleted`; `note` | new states |
| `tell` | `topic`, `data` | how many programs were told |

`base` is the revision (SHA-256 of the content), the `mtime` and `size` the file had, `absent`, or
`any`. `any` replaces whatever is there: only for content worked out afresh, never for an edit.

`changed` announces a save. `told` passes on what a program sent with `tell`; it is there for
selection and "show on model" between programs, which come with the first separate programs.

### Versions

The programs are updated one by one, and the service that runs is the one of the program that opened
the project first. So a newer program meets an older service, and the reverse. Two rules:

- **Only add.** A request, a parameter, a field of an answer, an event or an error code may be added.
  None is removed, renamed or given another meaning. A new parameter or field must be one the other
  side can ignore or miss: the service ignores parameters it does not know and answers an unknown
  request with `bad-request`; a program ignores fields and events it does not know, takes an unknown
  error code as `failed`, and works without an answer field that an older service does not send.
- **Anything else is a new protocol.** Then `PROTOCOL` in `store/wire.py` goes up, and the number the
  workbench sends with it. The service answers a `hello` that names another protocol, or none, with
  the error `other-protocol` and closes the connection. That program cannot save until both are
  updated or the others have closed the project, so this is a last resort.

A part file's own format is separate: see "A newer format is read-only" above.

## What goes through it

The manifest and the main files of the parts, with `loads.json` and `architecture.json`: the list is
`WATCHED` in `store/files.py`.

- **Engine:** actions with undo and redo, the ribbon's features, Run All, the foundation migrations,
  Revit changes, study variants, restoring a version, syncing, importing over a project, office
  results. They use `saengine.project.saving`: `read_part` gives the revision to save from.
- **Workbench:** every editor save and direct write, by one hook in `FileService.writeFile`. A
  conflict shows as the usual "content of the file is newer" with Compare and Overwrite.

Results, exports, drawings and side files are written directly. They are worked out again, not edited.

## Limits

- **OneDrive and similar** copy the folder to each computer, so the lock does not reach across.
  A synced change is noticed and not overwritten here, but the sync client may still make a conflict
  copy. Use Share for work on several computers.
- **SAEngine 0.0.53 and older** do not know the store. Their saves are noticed, and are not
  overwritten by programs that use it; they can still overwrite others.
- **Several files in the workbench** are one undo step but are saved one by one. If the second is
  refused, the first stays saved. The engine's own writes are all or none.
- **A killed service:** a save that was written but not yet confirmed is asked for again. If another
  program has saved the same file in between, the answer is a conflict although the save did go
  through. Nothing is lost; look at the file before making the change again.
- **Study variants** run by an earlier SAEngine must be run again before one can be applied: they do
  not say which project they were copied from.
- **No store:** when Python cannot be started, the workbench saves directly as before and says so.
- **Co-editing** still merges in the open editors. Each window saves through the store, where the same
  merged text saved twice is one save.
