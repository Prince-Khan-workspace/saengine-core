"""The project store: the one writer of a project's files (docs/project-store.md).

Every program of the suite saves through it. A save names the revision of each file it was made
from; a file that has changed since is never overwritten, the save is refused with
:class:`Conflict`. Files saved together are saved all or not at all. The other programs that have
the project open are told what changed.

- :func:`save` and :func:`read`: one save or read, for code that does not keep the project open.
- :class:`Store`: a program that keeps the project open, with the changes of the others.
- ``python -m saengine.store <project>``: the store service, started when the first program opens
  a project and gone soon after the last one closes it.

Only the standard library is imported here, so the service starts at once.
"""

from saengine.store.client import Store, read, save
from saengine.store.errors import Conflict, InUse, NewerFormat, StoreError, WriteLocked
from saengine.store.files import ABSENT, ANY, revision_of

__all__ = [
    "ABSENT",
    "ANY",
    "Conflict",
    "InUse",
    "NewerFormat",
    "Store",
    "StoreError",
    "WriteLocked",
    "read",
    "revision_of",
    "save",
]
