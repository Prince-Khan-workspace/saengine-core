"""The store service of one project: the process every program saves through.

It listens on this computer only, and answers a program that shows the token written in the lock
file, which needs access to the project folder. It ends when no program has been connected for
:data:`LINGER` seconds.
"""

from __future__ import annotations

import hmac
import logging
import os
import queue
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Any

from saengine.store.errors import BadRequest, OtherProtocol, StoreError
from saengine.store.files import ABSENT, ANY, Change, FileState, ProjectFiles
from saengine.store.lock import ProjectLock
from saengine.store.wire import PROTOCOL, Line, pack, unpack

LINGER = 3.0
#: How often the files are looked at for changes made outside the store [s].
WATCH = 1.0
#: Announcements a program may leave unread before it is taken for hung and disconnected.
BACKLOG = 10_000

_log = logging.getLogger(__name__)


class _Program:
    """One connected program. Announcements go through a queue, so a slow reader holds up nobody."""

    def __init__(self, line: Line, number: int, hello: dict[str, Any]) -> None:
        self.line = line
        self.number = number
        self.name = str(hello.get("program") or "A program")
        self.formats = {str(k): int(v) for k, v in dict(hello.get("formats") or {}).items()}
        self._out: queue.Queue[dict[str, Any] | None] = queue.Queue(BACKLOG)
        threading.Thread(target=self._send, daemon=True).start()

    def post(self, message: dict[str, Any] | None) -> None:
        try:
            self._out.put_nowait(message)
        except queue.Full:
            self.line.close()

    def _send(self) -> None:
        while (message := self._out.get()) is not None:
            try:
                self.line.send(message)
            except OSError:
                break
        self.line.close()


class Service:
    def __init__(self, root: Path, lock: ProjectLock, linger: float = LINGER) -> None:
        self.files = ProjectFiles(root)
        self._lock_file = lock
        self._linger = linger
        self._guard = threading.RLock()
        self._programs: dict[int, _Program] = {}
        self._joined = 0
        self._idle_since = time.monotonic()
        self._closing = False
        self._sequence = 0
        #: Tells a program that the service is not the one it was connected to before.
        self._epoch = secrets.token_hex(8)
        self._token = secrets.token_hex(32)
        try:
            self._recovered = self.files.recover()
        except StoreError:
            _log.exception("A save that was cut short is still to be finished")
            self._recovered = []  # The next save tries again.
        self._known: dict[str, FileState] = {}
        self._stamps: dict[str, tuple[int, int] | None] = {}
        for path in self.files.watched():
            try:
                self._note(self.files.read(path, patience=0)[1])
            except StoreError:
                pass  # Held by another program: looked at again later.

    def run(self) -> None:
        """Serves until every program has left."""
        listener = socket.create_server(("127.0.0.1", 0))
        try:
            port = listener.getsockname()[1]
            self._lock_file.describe({"port": port, "token": self._token, "protocol": PROTOCOL})
            threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
            while not self._leave():
                time.sleep(min(WATCH, self._linger / 2))
                try:
                    self._look()
                except Exception:  # noqa: BLE001 - the only writer must outlive a bad look
                    _log.exception("The project's files could not be looked at")
        finally:
            listener.close()
            self._lock_file.release()

    def _leave(self) -> bool:
        with self._guard:
            idle = time.monotonic() - self._idle_since
            self._closing = not self._programs and idle > self._linger
            return self._closing

    # --- programs ---

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                sock, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        sock.settimeout(10)  # a stranger that says nothing
        line = Line(sock)
        first = line.receive(1 << 16)
        hello = (first or {}).get("params")
        if not first or first.get("method") != "hello" or not isinstance(hello, dict):
            return line.close()
        try:
            # A copy of an open project's folder has a copy of its lock file too.
            same = os.path.samefile(str(hello.get("root")), self.files.root)
        except (OSError, ValueError):
            same = False
        if not same:
            return line.close()
        if not hmac.compare_digest(str(hello.get("token")).encode(), self._token.encode()):
            return line.close()
        if hello.get("protocol") != PROTOCOL:
            try:
                line.send({"id": first.get("id"), "error": _other_protocol(hello).to_json()})
            except OSError:
                pass
            return line.close()
        sock.settimeout(None)
        with self._guard:
            if self._closing:
                return line.close()  # The program starts the next service.
            try:
                program = _Program(line, self._joined, hello)
            except (TypeError, ValueError):
                return line.close()
            self._joined += 1
            self._programs[program.number] = program
        try:
            with self._guard:
                program.post({"id": first.get("id"), "result": self._welcome(program)})
            while (request := line.receive()) is not None:
                self._answer(program, request)
        finally:
            with self._guard:
                del self._programs[program.number]
                self._idle_since = time.monotonic()
            program.post(None)

    def _welcome(self, program: _Program) -> dict[str, Any]:
        self._look()
        return {
            "protocol": PROTOCOL,
            "epoch": self._epoch,
            "sequence": self._sequence,
            "program": program.number,
            "files": [s.to_json() for s in self._known.values() if s.revision != ABSENT],
            "recovered": self._recovered,
        }

    def _answer(self, program: _Program, request: dict[str, Any]) -> None:
        method, params = request.get("method"), request.get("params") or {}
        answer: dict[str, Any] = {"id": request.get("id")}
        # The answer is queued under the guard, so it and the announcements keep their order.
        with self._guard:
            try:
                if method == "read":
                    answer["result"] = self._read(params)
                elif method == "save":
                    answer["result"] = self._save(program, params)
                elif method == "tell":
                    answer["result"] = self._tell(program, params)
                elif method == "ping":
                    answer["result"] = {}
                else:
                    raise BadRequest(f"The project store does not know {method!r}.")
            except StoreError as error:
                answer["error"] = error.to_json()
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                answer["error"] = BadRequest(f"Not understood: {error!r}").to_json()
            except Exception as error:  # noqa: BLE001 - reported to the program that asked
                _log.exception("%s failed", method)
                answer["error"] = StoreError(f"The project store failed: {error}").to_json()
            program.post(answer)

    # --- requests ---

    def _read(self, params: dict[str, Any]) -> dict[str, Any]:
        data, state = self.files.read(self.files.path(params["path"]))
        return {**state.to_json(), **pack(data)}

    def _save(self, program: _Program, params: dict[str, Any]) -> dict[str, Any]:
        changes = [Change(c["path"], unpack(c), _base(c["base"])) for c in params["changes"]]
        states, changed = self.files.commit(changes, program.formats)
        if changed:
            self._announce(changed, program, str(params.get("note") or ""))
        return {"sequence": self._sequence, "files": [s.to_json() for s in states]}

    def _tell(self, program: _Program, params: dict[str, Any]) -> dict[str, Any]:
        """Passes a message (a selection, a cursor) on to the other programs; nothing is kept."""
        message = {
            "event": "told",
            "topic": str(params["topic"]),
            "data": params.get("data"),
            "by": program.name,
            "program": program.number,
        }
        others = [p for p in self._programs.values() if p is not program]
        for other in others:
            other.post(message)
        return {"programs": len(others)}

    # --- changes ---

    def _note(self, state: FileState) -> None:
        self._known[state.path] = state
        self._stamps[state.path] = self.files.stamps.get(state.path)

    def _announce(self, changed: list[FileState], by: _Program | None, note: str = "") -> None:
        self._sequence += 1
        for state in changed:
            self._note(state)
        message = {
            "event": "changed",
            "sequence": self._sequence,
            "files": [s.to_json() for s in changed],
            "by": by.name if by else None,
            "program": by.number if by else None,
            "note": note,
        }
        for program in self._programs.values():
            program.post(message)

    def _look(self) -> None:
        """Finds changes made without the store: by hand, a sync client, an older SAEngine."""
        with self._guard:
            changed = []
            for path in {**dict.fromkeys(self.files.watched()), **self._known}:
                if self.files.stamp(path) == self._stamps.get(path):
                    continue
                try:
                    state = self.files.read(path, patience=0)[1]
                except StoreError:
                    continue  # Held by another program: its stamp stays, so it is read later.
                before = self._known.get(path)
                if state.revision != (before.revision if before else ABSENT):
                    changed.append(state)
                else:
                    self._note(state)
            if changed:
                self._announce(changed, None)


def _other_protocol(hello: dict[str, Any]) -> OtherProtocol:
    name = str(hello.get("program") or "This program")
    return OtherProtocol(
        f"{name} and the program that opened this project first are too far apart in version to "
        f"save together (project store {hello.get('protocol')} and {PROTOCOL}). Update both, or "
        "close the other programs that have the project open. Nothing was saved."
    )


def _base(base: Any) -> str | tuple[int, int]:
    if isinstance(base, str):
        if base in (ABSENT, ANY) or len(base) == 64:
            return base
    elif isinstance(base, dict):
        return int(base["mtime"]), int(base["size"])
    raise BadRequest("A save must name what each file was changed from.")


def serve(root: str | Path, linger: float = LINGER) -> bool:
    """Runs the service of the project at ``root``; False when it has one already."""
    root = Path(root).resolve()
    # A program checking whether there is a service holds the lock for a moment.
    lock = ProjectLock.take(root, wait=2.0)
    if lock is None:
        return False
    try:
        service = Service(root, lock, linger)
    except BaseException:
        lock.release()
        raise
    service.run()
    return True
