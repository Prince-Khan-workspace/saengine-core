"""How a program reaches the project store."""

from __future__ import annotations

import itertools
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Self

from saengine.store.errors import InUse, StoreError, from_json
from saengine.store.files import ANY, Base, Change, FileState, ProjectFiles
from saengine.store.formats import KNOWN
from saengine.store.lock import ProjectLock, holder
from saengine.store.wire import PROTOCOL, Line, pack, unpack

#: How long to wait for a service that is starting, or a holder that is about to finish [s].
WAIT = 20.0

Content = str | bytes | None


def _bytes(content: Content) -> bytes | None:
    return content.encode("utf-8") if isinstance(content, str) else content


def start_service(root: str | Path, linger: float | None = None, direct: bool = False) -> None:
    """Starts the store service of ``root``. Unless ``direct``, through a process that ends at
    once, so ending this program and all it started leaves the service running."""
    command = [sys.executable, *(["-I"] if sys.flags.isolated else []), "-m", "saengine.store"]
    command += [str(root), *([] if direct else ["--start"])]
    if linger is not None:
        command += ["--linger", str(linger)]
    options: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        # Not the project: a process keeps the folder it runs in from being renamed.
        "cwd": Path(sys.executable).parent,
    }
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        options["creationflags"] = flags
    else:
        options["start_new_session"] = True
    process = subprocess.Popen(command, **options)
    if not direct:
        process.wait(WAIT)


def _connect(root: Path, hello: dict[str, Any]) -> tuple[Line, dict[str, Any]] | None:
    """A connection to the running service of ``root``, or None when none answers. Raises the
    service's reason when it refuses this program."""
    found = holder(root)
    if found.get("host") != socket.gethostname() or not isinstance(found.get("port"), int):
        return None
    try:
        sock = socket.create_connection(("127.0.0.1", found["port"]), timeout=5)
    except OSError:
        return None
    line = Line(sock)
    try:
        params = {**hello, "root": str(root), "token": found.get("token")}
        line.send({"id": 0, "method": "hello", "params": params})
        answer = line.receive()
        sock.settimeout(None)
    except OSError:
        answer = None
    if not answer or not isinstance(answer.get("result"), dict):
        line.close()
        if answer and isinstance(answer.get("error"), dict):
            raise from_json(answer["error"])
        return None
    return line, answer["result"]


def _hello(program: str, formats: Mapping[str, int] | None) -> dict[str, Any]:
    known = dict(KNOWN if formats is None else formats)
    return {"protocol": PROTOCOL, "program": program, "formats": known}


def _in_use(root: Path) -> InUse:
    host = holder(root).get("host")
    if host and host != socket.gethostname():
        return InUse(f"The project is open on {host}. Close it there to change it here.")
    return InUse("The project is being saved by another program that does not answer. Try again.")


class Store:
    """A project kept open by a program.

    ``on_event`` is called, on a thread of its own, with each ``changed`` and ``told`` message
    (docs/project-store.md), this program's own saves included. When the service ends unexpectedly
    another is started; ``on_event`` then gets ``{"event": "reopened", "files": [...]}``.
    """

    def __init__(
        self,
        root: str | Path,
        program: str = "SAEngine",
        on_event: Callable[[dict[str, Any]], None] | None = None,
        formats: Mapping[str, int] | None = None,
        linger: float | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self._hello = _hello(program, formats)
        self._linger = linger
        self._numbers = itertools.count(1)
        self._guard = threading.RLock()
        self._waiting: dict[int, queue.Queue[dict[str, Any] | None]] = {}
        self._events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._closed = False
        self._line: Line | None = None
        self.welcome: dict[str, Any] = {}
        self._open()
        if on_event:
            threading.Thread(target=self._deliver, args=(on_event,), daemon=True).start()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._guard:
            self._closed = True
            if self._line:
                self._line.close()
        self._events.put(None)

    # --- requests ---

    def read(self, path: str) -> tuple[bytes | None, FileState]:
        """The content of ``path`` (None when there is no such file) and its state."""
        answer = self._ask("read", {"path": path})
        return unpack(answer), _state(answer)

    def save(
        self, changes: Mapping[str, Content], bases: Mapping[str, Base], note: str = ""
    ) -> dict[str, FileState]:
        """Saves the files of ``changes`` (path to content, None to delete) together or not at
        all. ``bases`` names, for each, the revision it was changed from."""
        answer = self._ask("save", {"changes": _changes(changes, bases), "note": note})
        return {f["path"]: _state(f) for f in answer["files"]}

    def tell(self, topic: str, data: Any) -> int:
        """Passes ``data`` to the other programs that have the project open; how many there are."""
        return self._ask("tell", {"topic": topic, "data": data})["programs"]

    def _ask(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        # A request cut off by the service ending is asked again. A save that did go through is
        # then found done already, since the file holds its content.
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            with self._guard:
                if self._closed:
                    raise StoreError("The project is closed.")
                if self._line is None:
                    self._open()
                number, answers = next(self._numbers), queue.Queue(1)
                self._waiting[number] = answers
                line = self._line
            assert line is not None
            try:
                line.send({"id": number, "method": method, "params": params})
            except OSError:
                line.close()  # The receiving thread clears what is waiting.
            answer = answers.get()
            if answer is not None:
                if "error" in answer:
                    raise from_json(answer["error"])
                return answer["result"]
        raise StoreError("The project store does not stay open. Nothing was saved.")

    # --- the connection ---

    def _open(self) -> None:
        end = time.monotonic() + WAIT
        started = 0.0
        while True:
            if found := _connect(self.root, self._hello):
                break
            lock = ProjectLock.take(self.root)
            if lock is not None:
                lock.release()
                if time.monotonic() - started > 1.5:  # one may be starting
                    started = time.monotonic()
                    start_service(self.root, self._linger)
            elif holder(self.root).get("host") not in (None, socket.gethostname()):
                raise _in_use(self.root)
            if time.monotonic() > end:
                raise _in_use(self.root)
            time.sleep(0.05)
        self._line, self.welcome = found
        threading.Thread(target=self._receive, args=(self._line,), daemon=True).start()

    def _receive(self, line: Line) -> None:
        while (message := line.receive()) is not None:
            if "event" in message:
                self._events.put(message)
            elif answers := self._waiting.pop(message.get("id", -1), None):
                answers.put(message)
        line.close()
        with self._guard:
            if self._line is line:
                self._line = None
            waiting, self._waiting = self._waiting, {}
            closed = self._closed
        for answers in waiting.values():
            answers.put(None)
        if not closed:
            self._reopen()

    def _reopen(self) -> None:
        with self._guard:
            if self._closed:
                return
            if self._line is None:
                try:
                    self._open()
                except (StoreError, OSError):
                    return  # The next request tries again, and reports it.
            self._events.put({"event": "reopened", **self.welcome})

    def _deliver(self, on_event: Callable[[dict[str, Any]], None]) -> None:
        while (event := self._events.get()) is not None:
            on_event(event)


def _changes(changes: Mapping[str, Content], bases: Mapping[str, Base]) -> list[dict[str, Any]]:
    out = []
    for path, content in changes.items():
        base = bases[path]
        if not isinstance(base, str):
            base = {"mtime": base[0], "size": base[1]}  # type: ignore[assignment]
        out.append({"path": path, "base": base, **pack(_bytes(content))})
    return out


def _state(message: dict[str, Any]) -> FileState:
    found = message.get("format")
    return FileState(
        message["path"],
        message["revision"],
        message["mtime"],
        message["size"],
        (found[0], found[1]) if found else None,
    )


def read(root: str | Path, path: str) -> tuple[bytes | None, FileState]:
    """The content and state of ``path``. Reading needs no service: files are replaced whole."""
    files = ProjectFiles(root)
    return files.read(files.path(path))


def save(
    root: str | Path,
    changes: Mapping[str, Content],
    bases: Mapping[str, Base] | str = ANY,
    program: str = "SAEngine engine",
    note: str = "",
) -> dict[str, FileState]:
    """One save (see :meth:`Store.save`), through the project's service when a program has the
    project open, else straight away under the project's lock."""
    if isinstance(bases, str):
        bases = dict.fromkeys(changes, bases)
    folder = Path(root).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    hello = _hello(program, None)
    end = time.monotonic() + WAIT
    while True:
        lock = ProjectLock.take(folder)
        if lock is not None:
            try:
                files = ProjectFiles(folder)
                files.recover()
                wanted = [Change(p, _bytes(c), bases[p]) for p, c in changes.items()]
                return {s.path: s for s in files.commit(wanted, KNOWN)[0]}
            finally:
                lock.release()
        if found := _connect(folder, hello):
            line, answer = found[0], None
            params = {"changes": _changes(changes, bases), "note": note}
            try:
                line.send({"id": 1, "method": "save", "params": params})
                while (answer := line.receive()) is not None and answer.get("id") != 1:
                    pass
            except OSError:
                pass
            line.close()
            if answer is not None:
                if "error" in answer:
                    raise from_json(answer["error"])
                return {f["path"]: _state(f) for f in answer["result"]["files"]}
            # The service ended: asked again, as in Store._ask.
        if holder(folder).get("host") not in (None, socket.gethostname()):
            raise _in_use(folder)
        if time.monotonic() > end:
            raise _in_use(folder)
        time.sleep(0.05)
