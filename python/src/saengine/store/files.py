"""The files of one project and the only code that writes them: compare, then replace.

:class:`ProjectFiles` must be used by whoever holds the project's lock (:mod:`.lock`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import stat as modes
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from saengine.store.errors import BadRequest, Conflict, NewerFormat, StoreError, WriteLocked
from saengine.store.formats import format_of, is_newer

_log = logging.getLogger(__name__)

#: Base of a file that must not exist yet.
ABSENT = "absent"
#: Base of a file that is replaced whatever it holds: only for a result worked out afresh.
ANY = "any"

#: Files with these endings are left out of versions, sharing and archives already.
_STAGED = re.compile(r"\.store-[0-9a-f]{12}\.saengine-tmp$")
_JOURNAL = "project-store-save.saengine-tmp"
LOCK_NAME = "project-store.saengine-tmp"

#: Files every open project watches for changes made outside the store.
WATCHED = (
    "01 Soil Report/soil-report.json",
    "02 Project Settings/project-settings.json",
    "03 Materials/materials.json",
    "04 Objects/objects.json",
    "05 Floor Plan/floor-plan.json",
    "05 Floor Plan/loads.json",
    "05 Floor Plan/architecture.json",
    "05 Structural Model/structure.json",
    "06 BIM/bim.json",
    "07 MEP/mep.json",
    "08 FEM/model.osmodel",
    "09 Substructure/substructure.json",
    "10 BOQ/boq.json",
)

_PARTS = {path.lower() for path in WATCHED}


def is_part_file(path: str) -> bool:
    """Whether ``path`` (relative to the project) is one the store alone may write: the main
    files of the parts and the manifest."""
    path = path.replace("\\", "/").lower()
    return path in _PARTS or ("/" not in path and path.endswith(".saengine"))


#: How long a file held open by another program (a virus scanner, a sync client) is waited for.
PATIENCE = 3.0


def revision_of(data: bytes | str | None) -> str:
    """The revision of a file's content: the same bytes always have the same revision."""
    if data is None:
        return ABSENT
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


@dataclass(frozen=True)
class FileState:
    path: str
    revision: str
    #: Modification time [ms, whole] and size [bytes], as the workbench knows a file.
    mtime: int = 0
    size: int = 0
    format: tuple[str, int] | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "revision": self.revision,
            "mtime": self.mtime,
            "size": self.size,
            "format": list(self.format) if self.format else None,
        }


#: What a change was made from: a revision, ABSENT, ANY, or the (mtime, size) the file had.
Base = str | tuple[int, int]


@dataclass(frozen=True)
class Change:
    path: str
    #: The new content; None deletes the file.
    data: bytes | None
    base: Base


def _patiently(action, *args, patience: float | None = None) -> Any:
    """Windows refuses to replace or read a file for the moment another program has it open."""
    end = time.monotonic() + (PATIENCE if patience is None else patience)
    pause = 0.01
    while True:
        try:
            return action(*args)
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(pause)
            pause = min(pause * 2, 0.25)


def _drop(path: Path) -> None:
    """Removes a file of the store's own. One that cannot be removed does no harm, and goes with
    the next opening."""
    try:
        _patiently(path.unlink)
    except OSError:
        pass


class ProjectFiles:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(os.path.realpath(root))
        #: Revisions seen for a (path, mtime, size), so a base given as a stat finds its content.
        self._seen: dict[tuple[str, int, int], set[str]] = {}
        self._formats: dict[tuple[str, str], tuple[str, int] | None] = {}
        #: The :meth:`stamp` of each file when it was last read.
        self.stamps: dict[str, tuple[int, int] | None] = {}

    # --- paths ---

    def path(self, relative: str) -> str:
        """``relative`` in the one spelling the store uses; refuses anything outside the project."""
        if not isinstance(relative, str) or not relative or "\0" in relative:
            raise BadRequest("A file needs a path inside the project.")
        parts = relative.replace("\\", "/").split("/")
        if any(p in ("", ".", "..") or ":" in p or p != p.rstrip(" .") for p in parts):
            raise BadRequest(f"{relative} is not a path inside the project.", [relative])
        if parts[0].lower() == ".git" or parts[-1].lower().endswith(".saengine-tmp"):
            raise BadRequest(f"{relative} is not a file the project store writes.", [relative])
        # A link in the project could lead out of it.
        parent = Path(os.path.realpath(self.root.joinpath(*parts[:-1])))
        if parent != self.root and self.root not in parent.parents:
            raise BadRequest(f"{relative} leads outside the project.", [relative])
        return "/".join(parts)

    def _full(self, path: str) -> Path:
        return self.root.joinpath(*path.split("/"))

    # --- reading ---

    def read(self, path: str, patience: float | None = None) -> tuple[bytes | None, FileState]:
        """The content of ``path`` and its state; ``(None, ABSENT)`` when it does not exist."""
        full = self._full(path)
        try:
            for _ in range(20):
                before = _patiently(os.stat, full, patience=patience)
                data = _patiently(full.read_bytes, patience=patience)
                after = _patiently(os.stat, full, patience=patience)
                if (before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, len(data)):
                    break
                time.sleep(0.02)  # someone outside the store is writing it now
        except (FileNotFoundError, NotADirectoryError):
            self.stamps[path] = None
            return None, FileState(path, ABSENT)
        except OSError as error:
            raise StoreError(f"{path} cannot be read: {error.strerror}.", [path]) from error
        self.stamps[path] = (after.st_mtime_ns, after.st_size)
        return data, self._state(path, data, after)

    def _state(self, path: str, data: bytes, stat: os.stat_result) -> FileState:
        revision = revision_of(data)
        mtime, size = stat.st_mtime_ns // 1_000_000, len(data)
        # Node rounds the time to the nearest millisecond, from a float: just under half may go up.
        for time_ in {mtime, (stat.st_mtime_ns + 501_000) // 1_000_000}:
            self._seen.setdefault((path, time_, size), set()).add(revision)
        if (path, revision) not in self._formats:
            if len(self._formats) > 200:
                self._formats.clear()
            self._formats[path, revision] = format_of(path, data)
        return FileState(path, revision, mtime, size, self._formats[path, revision])

    def stamp(self, path: str) -> tuple[int, int] | None:
        """A cheap sign that ``path`` may have changed."""
        try:
            stat = os.stat(self._full(path))
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def watched(self) -> list[str]:
        try:
            names = sorted(e.name for e in os.scandir(self.root) if e.is_file())
        except OSError:
            names = []
        return [*(n for n in names if n.lower().endswith(".saengine")), *WATCHED]

    # --- writing ---

    def _matches(self, base: Base, now: FileState) -> bool:
        if base == ANY:
            return True
        if isinstance(base, str):
            return base == now.revision
        if now.revision == ABSENT:
            return False
        # The one content known for that time and size, which may since have been touched only.
        return self._seen.get((now.path, *base), set()) == {now.revision}

    def commit(
        self, changes: list[Change], formats: Mapping[str, int]
    ) -> tuple[list[FileState], list[FileState]]:
        """Saves ``changes`` together or not at all. Returns the state of every file named, and of
        those whose content is different now. ``formats``: what the saving program knows."""
        if (self.root / _JOURNAL).exists():
            self.recover()  # A save that was cut short is finished before another one.
        changes = [Change(self.path(c.path), c.data, c.base) for c in changes]
        if len({os.path.normcase(c.path) for c in changes}) != len(changes):
            raise BadRequest("A file is named twice in one save.")
        old: dict[str, bytes | None] = {}
        states: dict[str, FileState] = {}
        conflicts, newer, work = [], [], []
        for change in changes:
            data, state = self.read(change.path)
            old[change.path], states[change.path] = data, state
            if data == change.data:
                continue  # Already so: nothing to lose, nothing to write.
            if not self._matches(change.base, state):
                conflicts.append(change.path)
            elif is_newer(state.format, dict(formats)):
                newer.append(change.path)
            else:
                work.append(change)
        if newer:
            raise NewerFormat(
                f"{_names(newer)} was saved by a newer version of SAEngine. Update this program "
                "to change it; until then it can only be read here.",
                newer,
            )
        if conflicts:
            raise Conflict(
                f"{_names(conflicts)} was changed by another program since it was opened here. "
                "Nothing was overwritten.",
                conflicts,
            )
        if locked := [c.path for c in work if self._is_read_only(c.path)]:
            raise WriteLocked(f"{_names(locked)} is marked read-only.", locked)
        done = self._replace(work, old, states) if work else {}
        return [done.get(c.path, states[c.path]) for c in changes], list(done.values())

    def _is_read_only(self, path: str) -> bool:
        try:
            return not os.stat(self._full(path)).st_mode & modes.S_IWRITE
        except OSError:
            return False

    def _replace(
        self, work: list[Change], old: dict[str, bytes | None], states: dict[str, FileState]
    ) -> dict[str, FileState]:
        """Puts the new content in place, and returns its states: what was written here, not what
        another program may have made of the file since."""
        staged: dict[str, Path] = {}
        stats: dict[str, os.stat_result] = {}
        journal = self.root / _JOURNAL
        applied: list[Change] = []
        try:
            for change in work:
                path, stat = self._stage(change, states[change.path])
                staged[change.path], stats[change.path] = path, stat
            if len(work) > 1:
                entries = [
                    {
                        "path": c.path,
                        "staged": staged[c.path].name,
                        "old": states[c.path].revision,
                        "new": revision_of(c.data),
                    }
                    for c in work
                ]
                _patiently(_write, journal, json.dumps({"files": entries}).encode("utf-8"))
            # A program that does not use the store may have written while the files were staged.
            moved = [c.path for c in work if self.read(c.path)[0] != old[c.path]]
            if moved:
                raise Conflict(
                    f"{_names(moved)} was changed by another program just now. "
                    "Nothing was overwritten.",
                    moved,
                )
            for change in work:
                full = self._full(change.path)
                if change.data is None:
                    _patiently(full.unlink)
                    applied.append(change)
                    _drop(staged[change.path])
                else:
                    _patiently(os.replace, staged[change.path], full)
                    applied.append(change)
        except BaseException as error:
            # What is in place already is put beside its file again first: should the undo fail or
            # be cut off, the next save or opening finds everything it needs to finish this one.
            for change in applied:
                try:
                    _patiently(_write, staged[change.path], change.data or b"")
                except OSError:
                    _log.exception("%s could not be staged again", change.path)
            undone = self._put_back(applied, old)
            if undone:
                _drop(journal)
                for path in staged.values():
                    _drop(path)
            if isinstance(error, OSError) and not isinstance(error, StoreError):
                raise StoreError(
                    f"The save did not go through: {error.strerror or error}. "
                    + (
                        "Nothing was changed."
                        if undone
                        else "It is finished with the next save or opening."
                    ),
                    [c.path for c in work],
                ) from error
            raise
        _drop(journal)  # Without the staged files, which are used up, it says nothing.
        done = {}
        for change in work:
            path, stat = change.path, stats[change.path]
            if change.data is None:
                self.stamps[path] = None
                done[path] = FileState(path, ABSENT)
            else:
                self.stamps[path] = (stat.st_mtime_ns, stat.st_size)
                done[path] = self._state(path, change.data, stat)
        return done

    def _stage(self, change: Change, state: FileState) -> tuple[Path, os.stat_result]:
        """The new content on disk beside the file, ready to take its place in one step. For a
        file to delete, an empty one that says this has not been done yet."""
        full = self._full(change.path)
        full.parent.mkdir(parents=True, exist_ok=True)
        path = full.with_name(f"{full.name}.store-{secrets.token_hex(6)}.saengine-tmp")
        try:
            _write(path, change.data or b"")
            # A whole millisecond, later than the file it replaces (whose own time may be known
            # rounded up): programs order results by it.
            time_ = max(path.stat().st_mtime_ns // 1_000_000, state.mtime + 2) * 1_000_000
            os.utime(path, ns=(time_, time_))
            return path, path.stat()
        except BaseException:
            _drop(path)
            raise

    def _put_back(self, applied: list[Change], old: dict[str, bytes | None]) -> bool:
        try:
            for change in reversed(applied):
                full, before = self._full(change.path), old[change.path]
                if before is None:
                    _patiently(full.unlink)
                else:
                    path, _ = self._stage(
                        Change(change.path, before, ANY), FileState(change.path, "")
                    )
                    _patiently(os.replace, path, full)
        except OSError:
            return False
        return True

    # --- after a crash ---

    def recover(self) -> list[str]:
        """Finishes the save a stopped store left half done, and removes what it staged. Returns
        the copies made of content that could not take its place because the file had been changed
        since. StoreError, and the save still to be finished, when a file cannot be written now."""
        kept: list[str] = []
        journal = self.root / _JOURNAL
        try:
            entries = json.loads(_patiently(journal.read_bytes))["files"]
        except FileNotFoundError:
            entries = []
        except (ValueError, KeyError, TypeError):
            entries = []  # Stopped before the save began: the old files are whole.
        except OSError as error:
            raise StoreError(
                f"An earlier save could not be finished: {error.strerror or error}."
            ) from error
        for entry in entries:
            try:
                path, name = self.path(entry["path"]), entry["staged"]
                old, new = entry["old"], entry["new"]
            except (BadRequest, KeyError, TypeError):
                continue
            if not isinstance(name, str) or "/" in name or not _STAGED.search(name):
                continue
            full = self._full(path)
            staged = full.with_name(name)
            now = self.read(path)[1].revision
            if now == new or not staged.exists():
                continue
            try:
                if new == ABSENT:
                    if now == old:
                        _patiently(full.unlink)
                elif revision_of(_patiently(staged.read_bytes)) != new:
                    continue
                elif now == old:
                    _patiently(os.replace, staged, full)
                else:
                    stamp = time.strftime("%Y-%m-%d %H%M%S")
                    copy = full.with_name(f"{full.stem} (not saved {stamp}){full.suffix}")
                    _patiently(os.replace, staged, copy)
                    kept.append(copy.relative_to(self.root).as_posix())
            except OSError as error:
                raise StoreError(
                    f"An earlier save of {_names([path])} could not be finished: "
                    f"{error.strerror or error}.",
                    [path],
                ) from error
        _drop(journal)
        for folder in [self.root, *(p for p in self.root.iterdir() if p.is_dir())]:
            for path in folder.glob("*.saengine-tmp"):
                if _STAGED.search(path.name):
                    _drop(path)
        return kept


def _write(path: Path, data: bytes) -> None:
    with open(path, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def _names(paths: list[str]) -> str:
    names = [p.rsplit("/", 1)[-1] for p in paths]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
