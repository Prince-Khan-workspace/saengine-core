# SAEngine: Structural Analysis Engine
# Copyright (C) 2026 SAEngine contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""JSON-RPC 2.0 server over stdio (LSP base-protocol framing), built on pygls.

What every program's engine needs: the worker threads, the project's code pack in force, the lock on
its version history, and :func:`main`. The methods are in :mod:`saengine.rpc.shared` (every engine
has them) and in :mod:`saengine.rpc.programs` (one file for each program; the server serves those it
finds). A method that is not there is refused with the JSON-RPC error -32601.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, BinaryIO

from pygls.exceptions import JsonRpcMethodNotFound
from pygls.protocol import JsonRPCProtocol, JsonRPCRequestMessage, default_converter
from pygls.server import JsonRPCServer

from saengine import jobs
from saengine.codes import context as code_context
from saengine.rpc import programs


def _converter() -> Any:
    """pygls's converter with request params kept as the JSON objects they are. Its named
    tuples rename every key that is not a Python name (``from``, ``08 FEM``) to ``_0``, ``_1``…,
    so such keys were lost (a split proposal's ``from``: "KeyError: 'from'" on Apply).
    Notifications keep the named tuples (``$/cancelRequest`` reads ``params.id``)."""
    converter = default_converter()
    converter.register_structure_hook(JsonRPCRequestMessage, lambda obj, cls: cls(**obj))
    return converter


def _plain(value: Any) -> Any:
    """Request params as JSON values (named tuples, from older callers, turned back)."""
    if hasattr(value, "_asdict"):
        return {k: _plain(v) for k, v in value._asdict().items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


# This server only reads analysis results (each run writes them from its own process, the
# manifest last). On Windows HDF5 locks a file exclusively even to read it, so two threads
# reading the same case (the design checks, and the charts of a run that has just finished)
# failed with "unable to lock file": no locking here. Set before h5py loads HDF5.
os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")

# Long requests (EnergyPlus, tank designs, archives) run in these threads while the server keeps
# answering. Not pygls's ``server.thread()``: its pool also reads stdin, and a result computed
# there could wait for the client's next message before it was sent.
_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="saengine-rpc")
#: The design work (the design checks, required steel, proposals, interaction diagrams, the report
#: and the drawings, which take minutes on a large building) runs in threads of its own: four of
#: them at once no longer leave a save, a soil report or a table waiting for minutes behind them
#: (SM-11, B10-29 of usability walk 3: "Saving..." for 7.5 minutes, everything queued behind the
#: interaction diagrams).
_DESIGN_WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="saengine-design")


#: Parameters that name the project (or a file or folder inside it) a request works on.
_ROOT_PARAMS = ("projectRoot", "root", "projectPath", "modelFolder", "outDir")


def _request_root(params: Any) -> str | None:
    for key in _ROOT_PARAMS:
        value = params.get(key) if isinstance(params, dict) else getattr(params, key, None)
        if isinstance(value, str) and value:
            return value
    return None


def _scoped(handler: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """``handler`` run with the request's project as the code packs' project (integration glue:
    a project's own code packs, ``02 Project Settings/code-packs``, are found while it runs;
    :func:`saengine.codes.context.project`)."""

    @functools.wraps(handler)
    def call(params: Any) -> Any:
        root = _request_root(params)
        if root is None:
            return handler(params)
        with code_context.project(root) as found:
            pack = _project_pack(found)
            if pack is None:
                return handler(params)
            # Walk 4 (W4A-16): a project under another pack than the default works under its
            # own pack in every request (its bar sizes, masses, schedule standard), not only in
            # the handlers that set it themselves; the default pack's projects as before.
            with code_context.using(pack):
                return handler(params)

    return call


#: Project settings file -> ((mtime, size), its code pack id and overrides), read once a change.
_SETTINGS_PACKS: dict[str, tuple[tuple[int, int], dict[str, Any] | None]] = {}


def _project_pack(root: Any) -> Any:
    """The code pack the settings of the project at ``root`` choose when it is not the default
    pack (None for the default pack, no project or settings that cannot be read)."""
    if root is None:
        return None
    path = os.path.join(str(root), "02 Project Settings", "project-settings.json")
    try:
        stat = os.stat(path)
    except OSError:
        return None
    stamp = (stat.st_mtime_ns, stat.st_size)
    known = _SETTINGS_PACKS.get(path)
    if known is None or known[0] != stamp:
        try:
            with open(path, encoding="utf-8") as file:
                raw = json.load(file)
        except (OSError, ValueError):
            raw = None
        picked = (
            {k: raw[k] for k in ("codePack", "codeOverrides", "site") if k in raw}
            if isinstance(raw, dict)
            else None
        )
        if len(_SETTINGS_PACKS) >= 32:
            _SETTINGS_PACKS.clear()
        _SETTINGS_PACKS[path] = known = (stamp, picked)
    settings = known[1]
    if not settings or settings.get("codePack") in (None, "", code_context.DEFAULT_PACK):
        return None
    try:
        return code_context.pack_for(settings, root)
    except Exception:  # noqa: BLE001 - the handler reports a pack that cannot be used
        return None


def _in_worker(
    handler: Callable[[Any], Any], pool: ThreadPoolExecutor | None = None
) -> Callable[[Any], Any]:
    """``handler`` run in a worker thread (of ``pool``, default :data:`_WORKERS`); its answer is
    sent as soon as it is ready."""
    scoped = _scoped(handler)
    executor = pool or _WORKERS

    @functools.wraps(handler)
    async def run(params: Any) -> Any:
        # The request's job goes with the work into the worker thread (saengine.jobs).
        work = functools.partial(jobs.run_as, jobs.current(), scoped)
        return await asyncio.get_running_loop().run_in_executor(executor, work, params)

    return run


def _in_design_worker(handler: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """``handler`` run in a design thread (:data:`_DESIGN_WORKERS`)."""
    return _in_worker(handler, _DESIGN_WORKERS)


def _as_job(method: str, fn: Callable) -> Callable:
    """``fn`` (a feature's handler) counted as a job of ``method`` while it runs
    (:mod:`saengine.jobs`, the ``saengine/jobs`` answer)."""
    if asyncio.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def run_async(params: Any) -> Any:
            job, token = jobs.start(method)
            try:
                return await fn(params)
            finally:
                jobs.finish(job, token)

        return run_async

    @functools.wraps(fn)
    def run(params: Any) -> Any:
        job, token = jobs.start(method)
        try:
            return fn(params)
        finally:
            jobs.finish(job, token)

    return run


# The version history (dulwich hashing and writing every file of a project, which takes seconds
# with large drawings or scans) runs in its own threads, so neither the quick requests nor the
# long ones above wait behind a save; one operation at a time per project, so two saves, or a
# status read during a restore, never see a half-written index or branch.
_VERSIONS_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="saengine-versions")
_PROJECT_LOCKS: dict[str, threading.Lock] = {}
_PROJECT_LOCKS_GUARD = threading.Lock()


def _project_lock(root: str) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(root))
    with _PROJECT_LOCKS_GUARD:
        return _PROJECT_LOCKS.setdefault(key, threading.Lock())


def _versions_worker(handler: Callable[[dict[str, Any]], Any]) -> Callable[[Any], Any]:
    """``handler`` (given the plain params) run in a versions thread under its project's lock."""

    def locked(params: Any) -> Any:
        args = _plain(params)
        lock = _project_lock(str(args["projectRoot"]))
        if lock.locked():
            jobs.note("Waiting for another version operation on the project")
        with lock, code_context.project(args["projectRoot"]):
            jobs.note(None)
            return handler(args)

    @functools.wraps(handler)
    async def run(params: Any) -> Any:
        work = functools.partial(jobs.run_as, jobs.current(), locked)
        return await asyncio.get_running_loop().run_in_executor(_VERSIONS_WORKERS, work, params)

    return run


class _Protocol(JsonRPCProtocol):
    def _get_handler(self, feature_name: str) -> Any:
        try:
            return super()._get_handler(feature_name)
        except JsonRpcMethodNotFound:
            raise JsonRpcMethodNotFound(
                f"This engine has no method {feature_name!r}: it belongs to a program that is not "
                "installed here, or to another version."
            ) from None


def create_server() -> JsonRPCServer:
    """The server with the shared methods and those of the programs that are present."""
    from saengine.rpc import shared

    server = JsonRPCServer(protocol_cls=_Protocol, converter_factory=_converter)
    feature = server.feature

    def scoped_feature(*args: Any, **kwargs: Any) -> Callable[[Callable], Callable]:
        register = feature(*args, **kwargs)

        def decorate(fn: Callable) -> Callable:
            handler = fn if asyncio.iscoroutinefunction(fn) else _scoped(fn)
            name = args[0] if args else kwargs.get("feature_name")
            quick = name in ("saengine/jobs", "saengine/cancelJobs", "actions/cancel")
            return register(handler if quick else _as_job(str(name), handler))

        return decorate

    server.feature = scoped_feature  # type: ignore[method-assign]

    shared.register(server)
    for program in programs.installed():
        program.register(server)
    return server


def _claim_stdout() -> BinaryIO:
    """Keep the real stdout for the protocol and send fd 1 to stderr.

    Native libraries (OpenSees, HDF5) print straight to fd 1; without this a stray
    banner would corrupt the JSON-RPC stream.
    """
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return os.fdopen(protocol_fd, "wb", buffering=0)


def _claim_stdin() -> BinaryIO:
    """Keep the real stdin for the protocol and give fd 0 the null device.

    On Windows a pipe with a read pending (the protocol reader waits on stdin between messages)
    blocks every other call on it, and each native extension loaded for the first time (scipy,
    OpenBLAS) asks the standard input for its type: an import in a worker thread then waited
    for the client's next message. The protocol reads its own duplicate of the pipe instead,
    and programs started by the backend no longer inherit (and could read) it.
    """
    protocol_fd = os.dup(0)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    return os.fdopen(protocol_fd, "rb")


def main() -> int:
    stdin = _claim_stdin()
    stdout = _claim_stdout()
    server = create_server()
    # numpy's extension must finish initialising before any thread imports it: two threads
    # importing it at once fail with "partially initialized module" (seen on the first soil
    # report while the warm-ups ran). So import it here, then warm up in one thread, in turn.
    import numpy  # noqa: F401
    import shapely  # noqa: F401 - the same for shapely, which the warm-ups import too

    # And the project settings (and the code packs behind them), which every request reads to
    # put its project's pack in force and the warm-ups import too: a request racing the
    # warm-up thread got "cannot import name 'ProjectSettings' from partially initialized
    # module".
    import saengine.library.settings

    # And the versions and sharing modules (dulwich behind them): a project opens with
    # versions/status and share/status at once, each on its own versions thread.
    import saengine.project.share
    import saengine.project.versions  # noqa: F401

    # Diagnostics: with SAENGINE_HANG_DUMP=<file>, every thread's stack is appended to the file
    # once a minute, to see where a request hangs.
    hang_dump = os.environ.get("SAENGINE_HANG_DUMP")
    if hang_dump:
        import faulthandler

        faulthandler.dump_traceback_later(60, repeat=True, file=open(hang_dump, "a"))  # noqa: SIM115

    warmers = [p.warm for p in programs.installed() if hasattr(p, "warm")]

    def warm() -> None:
        for warmer in warmers:
            warmer()

    if warmers:
        threading.Thread(target=warm, name="warm-imports", daemon=True).start()
    server.start_io(stdin, stdout)
    return 0
