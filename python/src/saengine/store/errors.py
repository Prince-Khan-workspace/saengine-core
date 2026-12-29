"""What the project store refuses, as errors that cross from the service to a program."""

from __future__ import annotations

from typing import Any


class StoreError(OSError):
    """A save or read that did not happen. An OSError, as any file that cannot be written."""

    code = "failed"

    def __init__(self, message: str, paths: list[str] | None = None) -> None:
        super().__init__(message)
        self.paths = paths or []

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), "paths": self.paths}


class Conflict(StoreError):
    """Another program changed ``paths`` since they were read."""

    code = "conflict"


class NewerFormat(StoreError):
    """``paths`` were written by a newer program; this one may read them but never rewrite them."""

    code = "newer-format"


class WriteLocked(StoreError):
    """``paths`` are marked read-only."""

    code = "write-locked"


class InUse(StoreError):
    """The project is open on another computer, whose store is its only writer."""

    code = "in-use"


class OtherProtocol(StoreError):
    """The programs that have the project open speak another version of the store's messages."""

    code = "other-protocol"


class BadRequest(StoreError):
    """A path outside the project, or a request that is not understood."""

    code = "bad-request"


_KINDS = (StoreError, Conflict, NewerFormat, WriteLocked, InUse, OtherProtocol, BadRequest)
_BY_CODE = {c.code: c for c in _KINDS}


def from_json(error: dict[str, Any]) -> StoreError:
    kind = _BY_CODE.get(error.get("code", ""), StoreError)
    return kind(str(error.get("message", "The save failed.")), list(error.get("paths") or []))
