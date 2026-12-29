"""How the engine writes a project's files: the part files and the manifest through the project
store (:mod:`saengine.store`), anything else (exports, results) straight to its place, whole."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from contextvars import ContextVar
from pathlib import Path

from saengine.project import ownership
from saengine.store import ABSENT, ANY, StoreError, revision_of, save
from saengine.store.files import WATCHED, Base, is_part_file

__all__ = [
    "ABSENT",
    "ANY",
    "StoreError",
    "is_part_file",
    "like_file",
    "read_part",
    "revision_of",
    "save_part",
    "save_parts",
    "write_atomic",
]


def read_part(path: Path) -> tuple[str | None, str]:
    """The text of ``path`` with its line endings as they are (None when there is none), and its
    revision: the base of a change made from it."""
    try:
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None, ABSENT
    return data.decode("utf-8"), revision_of(data)


def like_file(path: Path, text: str) -> str:
    """``text`` with the line endings ``path`` has now (CRLF when it has more of them; the
    platform's for a new file or one line) and its byte order mark."""
    data = path.read_bytes() if path.is_file() else b""
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    text = text.replace("\r\n", "\n")
    if crlf > lf if (crlf or lf) else os.name == "nt":
        text = text.replace("\n", "\r\n")
    return ("\ufeff" if data.startswith(b"\xef\xbb\xbf") else "") + text.removeprefix("\ufeff")


def write_atomic(path: Path, data: str | bytes) -> None:
    """Writes ``data`` as given to ``path``, which is never seen half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{secrets.token_hex(6)}.saengine-tmp")
    try:
        temp.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


#: The revisions of the part files saved while a feature runs, by full path, for its guard
#: (:class:`saengine.features.part_files.Guard`), which may undo those saves and no others.
SAVED: ContextVar[dict[Path, set[str]] | None] = ContextVar("saved", default=None)


def _save(
    root: Path,
    texts: Mapping[str, str | bytes | None],
    bases: Mapping[str, Base],
    note: str,
    whole: bool,
) -> None:
    if not whole:
        ownership.check(root, texts)
    save(root, texts, bases, note=note)
    if (saved := SAVED.get()) is not None:
        for path, text in texts.items():
            saved.setdefault(Path(os.path.realpath(root / path)), set()).add(revision_of(text))


def _root_of(path: Path) -> Path | None:
    """The project ``path`` is a part file of."""
    if path.suffix.lower() == ".saengine":
        return path.parent
    for part in WATCHED:
        depth = part.count("/") + 1
        if Path(*path.parts[-depth:]).as_posix().lower() == part.lower():
            return path.parents[depth - 1]
    return None


def save_part(
    path: str | Path, text: str, base: Base = ANY, note: str = "", *, whole: bool = False
) -> None:
    """Writes ``text`` as given to ``path``. For a part file ``base`` is the revision it was
    changed from (:func:`read_part`); :class:`~saengine.store.Conflict` when another program has
    changed it since. ``ANY`` is only for content that does not come from the file.
    ``whole`` as in :func:`save_parts`."""
    path = Path(os.path.abspath(path))
    root = _root_of(path)
    if root is None:
        write_atomic(path, text)
    else:
        name = path.relative_to(root).as_posix()
        _save(root, {name: text}, {name: base}, note, whole)


def save_parts(
    root: str | Path,
    texts: Mapping[str, str | bytes | None],
    bases: Mapping[str, Base] | None = None,
    note: str = "",
    *,
    whole: bool = False,
) -> None:
    """Writes the files of ``texts`` (paths in the project; None deletes) together or not at
    all. A path missing from ``bases`` is replaced whatever it holds.
    ``whole``: a project is made, unpacked, restored or synchronised, or a temporary copy is
    changed, which any program may do;
    else a separate program is refused what it does not own (:mod:`.ownership`)."""
    _save(Path(root), texts, {path: (bases or {}).get(path, ANY) for path in texts}, note, whole)
