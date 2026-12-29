"""The project store (docs/project-store.md): one writer, no lost edits, all or nothing."""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from saengine.store import (
    ABSENT,
    ANY,
    Conflict,
    InUse,
    NewerFormat,
    Store,
    StoreError,
    WriteLocked,
    read,
    revision_of,
    save,
)
from saengine.store import files as store_files
from saengine.store.errors import BadRequest, OtherProtocol
from saengine.store.files import LOCK_NAME, Change, ProjectFiles
from saengine.store.formats import KNOWN, format_of
from saengine.store.lock import ProjectLock, holder

SAMPLE = Path(__file__).parents[2] / "workbench/resources/saengine/samples/Sample Frame"
SOIL, BIM, MATERIALS = "01 Soil Report/soil-report.json", "06 BIM/bim.json", "03 Materials/materials.json"  # fmt: skip


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "Tower é"
    shutil.copytree(SAMPLE, root)
    return root


def open_store(root: Path, program: str = "A", **options) -> Store:
    return Store(root, program, linger=0.5, **options)


def left_behind(root: Path) -> list[str]:
    return [p.name for p in root.rglob("*.saengine-tmp") if p.name != LOCK_NAME]


def wait_for(check, seconds: float = 15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.05)
    raise AssertionError("it did not happen in time")


def kill_service(root: Path) -> int:
    pid = holder(root)["pid"]
    os.kill(pid, 9)
    return pid


# --- saving ---------------------------------------------------------------------------------


def test_opening_and_closing_changes_no_file(project: Path) -> None:
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    with open_store(project) as store:
        files = {f["path"]: f for f in store.welcome["files"]}
        assert files[BIM]["revision"] == revision_of((project / BIM).read_bytes())
        assert files[BIM]["format"] == ["saengine.bim", 2]
        assert "Sample Frame.saengine" in files
        # Saving what is there already writes nothing: the file keeps its time too.
        data, state = store.read(BIM)
        stamp = (project / BIM).stat().st_mtime_ns
        assert store.save({BIM: data}, {BIM: "0" * 64})[BIM].revision == state.revision
        assert (project / BIM).stat().st_mtime_ns == stamp
    wait_for(lambda: not (project / LOCK_NAME).exists())
    assert {p: p.read_bytes() for p in project.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("content", [b"\xef\xbb\xbf{}\r\n", b'{"a":"\xe0\xa6\x95"}', b"\xff\x00\r"])
def test_bytes_are_kept_exactly(project: Path, content: bytes) -> None:
    with open_store(project) as store:
        store.save({"notes/a.bin": content}, {"notes/a.bin": ABSENT})
        assert store.read("notes/a.bin")[0] == content
    assert (project / "notes/a.bin").read_bytes() == content


def test_a_file_changed_by_another_program_is_not_overwritten(project: Path) -> None:
    with open_store(project, "Soil") as one, open_store(project, "FEM") as two:
        data, state = one.read(SOIL)
        assert data is not None
        mine, theirs = data + b" ", data + b"\n"  # the same size, which the editors used to miss
        saved = two.save({SOIL: theirs}, {SOIL: state.revision})[SOIL]
        with pytest.raises(Conflict) as refused:
            one.save({SOIL: mine}, {SOIL: state.revision})
        assert refused.value.paths == [SOIL]
        assert one.read(SOIL)[0] == theirs
        one.save({SOIL: mine}, {SOIL: saved.revision})
        assert (project / SOIL).read_bytes() == mine


def test_a_base_may_be_the_files_time_and_size(project: Path) -> None:
    with open_store(project) as store:
        first = store.read(SOIL)[1]
        second = store.save({SOIL: "{}"}, {SOIL: (first.mtime, first.size)})[SOIL]
        assert second.mtime > first.mtime
        with pytest.raises(Conflict):
            store.save({SOIL: "{ }"}, {SOIL: (first.mtime, first.size)})
        store.save({SOIL: "{ }"}, {SOIL: (second.mtime, second.size)})
        with pytest.raises(Conflict):
            store.save({SOIL: "x"}, {SOIL: ABSENT})
        with pytest.raises(Conflict):
            store.save({"new.json": "x"}, {"new.json": (first.mtime, first.size)})


def test_files_saved_together_are_all_saved_or_none(project: Path) -> None:
    with open_store(project) as store:
        bases = {p: store.read(p)[1].revision for p in (SOIL, BIM)}
        before = {p: (project / p).read_bytes() for p in (SOIL, BIM, MATERIALS)}
        with pytest.raises(Conflict) as refused:
            store.save({SOIL: "1", BIM: "2", MATERIALS: "3"}, {**bases, MATERIALS: "0" * 64})
        assert refused.value.paths == [MATERIALS]
        assert {p: (project / p).read_bytes() for p in before} == before
        store.save({SOIL: "1", BIM: None}, bases)
        assert (project / SOIL).read_text() == "1"
        assert not (project / BIM).exists()
    assert not left_behind(project)


def test_a_file_that_cannot_be_replaced_undoes_the_others(project: Path, monkeypatch) -> None:
    monkeypatch.setattr(store_files, "PATIENCE", 0.05)
    files = ProjectFiles(project)
    before = {p: (project / p).read_bytes() for p in (SOIL, BIM)}
    replace = os.replace

    def refuse(source, target) -> None:
        if Path(target).name == "bim.json":
            raise PermissionError(13, "in use")
        replace(source, target)

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(StoreError, match="Nothing was changed"):
        files.commit([Change(SOIL, b"1", ANY), Change(BIM, b"2", ANY)], KNOWN)
    assert {p: (project / p).read_bytes() for p in before} == before
    assert not left_behind(project)


@pytest.mark.parametrize("stop_after", [0, 1, 2])
def test_a_save_cut_off_by_a_crash_is_finished(project: Path, monkeypatch, stop_after: int) -> None:
    class Crash(BaseException):
        pass

    done = []
    replace = os.replace

    def crash(source, target) -> None:
        if len(done) == stop_after:
            raise Crash
        replace(source, target)
        done.append(target)

    files = ProjectFiles(project)
    changes = [Change(SOIL, b"1", ANY), Change(BIM, b"2", ANY), Change(MATERIALS, b"3", ANY)]
    monkeypatch.setattr(os, "replace", crash)
    monkeypatch.setattr(ProjectFiles, "_put_back", lambda *_: False)  # it had no time to
    with pytest.raises(Crash):
        files.commit(changes, KNOWN)
    monkeypatch.undo()
    assert left_behind(project)
    if stop_after == 1:
        (project / BIM).write_bytes(b"edited by hand after the crash")
    kept = ProjectFiles(project).recover()
    assert (project / SOIL).read_bytes() == b"1"
    assert (project / MATERIALS).read_bytes() == b"3"
    if stop_after == 1:
        assert (project / BIM).read_bytes() == b"edited by hand after the crash"
        assert [(project / k).read_bytes() for k in kept] == [b"2"]
    else:
        assert (project / BIM).read_bytes() == b"2"
        assert not kept
    assert not left_behind(project)


@pytest.mark.parametrize(
    "path",
    ["../x.json", "/x.json", "C:/x.json", "a//b", ".git/config", "", "a/../../x", "x.json:s",
     "x.json.", LOCK_NAME, "a\\..\\..\\x"],
)  # fmt: skip
def test_only_files_of_the_project_are_written(project: Path, path: str) -> None:
    with pytest.raises(BadRequest):
        save(project, {path: "x"})


# --- formats --------------------------------------------------------------------------------


def test_an_older_program_never_rewrites_a_newer_file(project: Path) -> None:
    newer = {**KNOWN, "saengine.soilReport": 2}
    with open_store(project, "New", formats=newer) as new, open_store(project, "Old") as old:
        _, state = new.read(SOIL)
        text = '{"schema": "saengine.soilReport/2", "more": 1}'
        saved = new.save({SOIL: text}, {SOIL: state.revision})[SOIL]
        assert old.read(SOIL)[1].format == ("saengine.soilReport", 2)
        for base in (saved.revision, ANY):
            with pytest.raises(NewerFormat, match="newer version"):
                old.save({SOIL: "{}"}, {SOIL: base})
            with pytest.raises(NewerFormat):
                old.save({SOIL: None}, {SOIL: base})
        assert (project / SOIL).read_text() == text
        new.save({SOIL: text + " "}, {SOIL: saved.revision})
    wait_for(lambda: not (project / LOCK_NAME).exists())
    with pytest.raises(NewerFormat):
        save(project, {SOIL: "{}"})


def test_formats_are_those_of_the_models() -> None:
    from opensees_studio.services.persistence import SCHEMA_VERSION

    from saengine.library import (
        architecture,
        bim,
        floorplan,
        line_loads,
        materials,
        mep,
        objects,
        settings,
        soil,
        structure,
        substructure,
    )

    source = "\n".join(
        Path(m.__file__).read_text(encoding="utf-8")
        for m in (architecture, bim, floorplan, line_loads, materials, mep, objects, settings,
                  soil, structure, substructure)
    )  # fmt: skip
    source += (Path(soil.__file__).parents[1] / "boq/quantities.py").read_text(encoding="utf-8")
    for name, version in KNOWN.items():
        if name == "saengine.analysisModel":
            assert version == SCHEMA_VERSION
        elif name != "saengine.project":
            assert f'"{name}/{version}"' in source, name
            newest = max(int(v) for v in re.findall(rf'"{re.escape(name)}/(\d+)"', source))
            assert newest == version, name


def test_format_of_a_file() -> None:
    assert format_of("x/a.json", b'{"schema": "saengine.bim/2"}') == ("saengine.bim", 2)
    assert format_of("Tower.saengine", b'\xef\xbb\xbf{"schema": 3}') == ("saengine.project", 3)
    assert format_of("08 FEM/model.osmodel", b'{"schema_version": 2}') == ("saengine.analysisModel", 2)  # fmt: skip
    for text in (b'{"schema": 1, "part": "soil"}', b'{"schema": ', b"[]", b"{}", None):
        assert format_of("01 Soil Report/soil-report.json", text) is None


# --- programs together ----------------------------------------------------------------------


def test_the_others_are_told_what_changed(project: Path) -> None:
    events: queue.Queue[dict] = queue.Queue()
    with open_store(project, "Hub", on_event=events.put), open_store(project, "Soil") as soil:
        base = soil.read(SOIL)[1].revision
        saved = soil.save({SOIL: "{}"}, {SOIL: base}, note="Add borehole")[SOIL]
        event = events.get(timeout=5)
        assert (event["event"], event["by"], event["note"]) == ("changed", "Soil", "Add borehole")
        assert [(f["path"], f["revision"]) for f in event["files"]] == [(SOIL, saved.revision)]
        # A change made without the store: an older SAEngine, a sync client, by hand.
        (project / BIM).write_text("{ }")
        event = events.get(timeout=5)
        assert (event["by"], event["files"][0]["path"]) == (None, BIM)
        with pytest.raises(Conflict):
            soil.save({BIM: "x"}, {BIM: revision_of((SAMPLE / BIM).read_bytes())})
        assert soil.tell("selection", {"ids": ["C1"]}) == 1
        event = events.get(timeout=5)
        assert (event["topic"], event["data"], event["by"]) == ("selection", {"ids": ["C1"]}, "Soil")  # fmt: skip


def test_a_single_save_goes_through_the_open_store(project: Path) -> None:
    events: queue.Queue[dict] = queue.Queue()
    data, state = read(project, SOIL)
    assert save(project, {SOIL: "{}"}, {SOIL: state.revision})[SOIL].revision == revision_of("{}")
    assert not (project / LOCK_NAME).exists()  # nobody had it open
    with open_store(project, on_event=events.put):
        save(project, {SOIL: data}, {SOIL: revision_of("{}")}, program="Command line")
        assert events.get(timeout=5)["by"] == "Command line"
        with pytest.raises(Conflict):
            save(project, {SOIL: "x"}, {SOIL: revision_of("{}")})


def test_the_service_ends_with_the_last_program(project: Path) -> None:
    one, two = open_store(project), open_store(project)
    pid = holder(project)["pid"]
    one.close()
    time.sleep(1.5)
    assert two.read(SOIL)[0]
    assert holder(project)["pid"] == pid
    two.close()
    wait_for(lambda: not (project / LOCK_NAME).exists())
    with open_store(project) as again:
        assert again.read(SOIL)[0]


def test_a_killed_service_is_replaced_and_nothing_is_lost(project: Path) -> None:
    events: queue.Queue[dict] = queue.Queue()
    with open_store(project, on_event=events.put) as store:
        base = store.read(SOIL)[1].revision
        kill_service(project)
        saved = store.save({SOIL: "{}"}, {SOIL: base})[SOIL]
        assert saved.revision == revision_of((project / SOIL).read_bytes())
        assert wait_for(lambda: events.get(timeout=10)["event"] == "reopened")


def test_a_project_open_on_another_computer_is_not_written(project: Path, monkeypatch) -> None:
    lock = ProjectLock.take(project)
    assert lock is not None
    monkeypatch.setattr(socket, "gethostname", lambda: "SITE-PC")
    lock.describe({"port": 1, "token": "x"})
    monkeypatch.undo()
    before = (project / SOIL).read_bytes()
    for attempt in (lambda: save(project, {SOIL: "x"}), lambda: open_store(project)):
        with pytest.raises(InUse, match="SITE-PC"):
            attempt()
    assert (project / SOIL).read_bytes() == before
    lock.release()
    save(project, {SOIL: "x"})


def test_a_stranger_is_not_answered(project: Path) -> None:
    with open_store(project):
        port = holder(project)["port"]
        for text in (b"GET / HTTP/1.1\r\n\r\n", b'{"id":1,"method":"hello","params":{"token":"x"}}\n',
                     b'{"id":1,"method":"save","params":{}}\n'):  # fmt: skip
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(text)
                try:
                    assert sock.recv(100) == b""
                except ConnectionError:
                    pass


@pytest.mark.parametrize("protocol", [2, None])
def test_another_protocol_is_refused_at_once(project: Path, monkeypatch, protocol) -> None:
    before = (project / SOIL).read_bytes()
    with open_store(project) as store:
        monkeypatch.setattr("saengine.store.client.PROTOCOL", protocol)
        start = time.monotonic()
        with pytest.raises(OtherProtocol, match="Soil and the program that opened"):
            open_store(project, "Soil")
        with pytest.raises(OtherProtocol):
            save(project, {SOIL: "x"})
        assert time.monotonic() - start < 10  # not the wait for a service that does not answer
        assert (project / SOIL).read_bytes() == before
        # The programs that speak it go on.
        store.save({SOIL: "{}"}, {SOIL: revision_of(before)})


# --- the gate: separate processes edit one project ------------------------------------------

_EDITOR = """
import json, sys, time
from saengine.store import Conflict, Store, read, save, ABSENT
root, name, count, way = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
pause = float(sys.argv[5])
A, B = "06 BIM/bim.json", "10 BOQ/boq.json"
store = Store(root, name, linger=0.5) if way == "open" else None
conflicts = 0
for n in range(count):
    while True:
        (a, sa), (b, sb) = (store.read(p) if store else read(root, p) for p in (A, B))
        a, b = json.loads(a), json.loads(b)
        if a != b:
            continue  # read between the two files of one save
        if f"{name}-{n}" in a:
            break  # saved, but the service was killed before it could say so
        a.append(f"{name}-{n}")
        text = json.dumps(a)
        try:
            args = ({A: text, B: text}, {A: sa.revision, B: sb.revision})
            store.save(*args) if store else save(root, *args)
            break
        except Conflict:
            conflicts += 1
    time.sleep(pause)
print(conflicts)
"""


@pytest.mark.parametrize("killing", [False, True])
def test_separate_processes_edit_one_project_and_lose_nothing(project: Path, killing: bool) -> None:
    paths = [project / BIM, project / "10 BOQ/boq.json"]
    for path in paths:
        path.write_text("[]")
    count = 25
    ways = {"Soil": "open", "FEM": "open", "Tool": "once"}
    env = {**os.environ, "PYTHONPATH": str(Path(store_files.__file__).parents[2])}
    editors = [
        subprocess.Popen(
            [sys.executable, "-c", _EDITOR, str(project), name, str(count), way,
             "0.02" if killing else "0"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for name, way in ways.items()
    ]  # fmt: skip
    stop = threading.Event()

    kills = []

    def kill_now_and_then() -> None:
        # By the edits saved and not by the clock: a fast computer would be done before the first
        # kill, and on a busy one nothing would ever be saved.
        done = 0
        while not stop.wait(0.01):
            try:
                now = len(json.loads(paths[0].read_bytes()))
                if now >= done + 8 and holder(project).get("port"):
                    kill_service(project)
                    kills.append(now)
                    done = now
            except (OSError, ValueError, KeyError):
                pass  # being replaced at this moment

    if killing:
        threading.Thread(target=kill_now_and_then, daemon=True).start()
    try:
        results = [e.communicate(timeout=120) for e in editors]
    finally:
        stop.set()
        for e in editors:
            e.kill()
    assert all(e.returncode == 0 for e in editors), results
    assert len(kills) > 2 or not killing
    ProjectFiles(project).recover()
    one, two = (json.loads(p.read_text()) for p in paths)
    assert one == two
    assert sorted(one) == sorted(f"{name}-{n}" for name in ways for n in range(count))
    for name in ways:  # each program's edits in the order it made them
        assert [x for x in one if x.startswith(name)] == [f"{name}-{n}" for n in range(count)]
    assert not left_behind(project)


# --- found in review ---


def _held(path: Path):
    """Opens ``path`` as a virus scanner or sync client does: nobody else may read or replace it."""
    import ctypes

    handle = ctypes.windll.kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (-1, 0xFFFFFFFF)
    return lambda: ctypes.windll.kernel32.CloseHandle(handle)


windows = pytest.mark.skipif(os.name != "nt", reason="files are locked on Windows only")


@pytest.mark.parametrize("fraction", [0, 123_400, 499_900, 500_000, 787_900, 999_900])
def test_the_time_of_a_file_is_known_as_the_workbench_rounds_it(tmp_path: Path, fraction: int):
    path = tmp_path / "10 BOQ" / "boq.json"
    path.parent.mkdir()
    path.write_bytes(b"{}\n")
    ns = 1_798_450_189_833_000_000 + fraction
    os.utime(path, ns=(ns, ns))
    ns = path.stat().st_mtime_ns
    nearest = (ns + 500_000) // 1_000_000
    save(tmp_path, {"10 BOQ/boq.json": '{"a": 1}\n'}, {"10 BOQ/boq.json": (nearest, 3)})
    assert path.read_text() == '{"a": 1}\n'


def test_a_read_only_file_is_reported_as_such(tmp_path: Path):
    path = tmp_path / "10 BOQ" / "boq.json"
    path.parent.mkdir()
    path.write_bytes(b"{}\n")
    path.chmod(0o444)
    with pytest.raises(WriteLocked):
        save(tmp_path, {"10 BOQ/boq.json": "[]\n"})
    path.chmod(0o644)
    assert path.read_bytes() == b"{}\n"


@windows
def test_a_file_held_by_another_program_does_not_stop_the_store(tmp_path: Path):
    for name in ("10 BOQ/boq.json", "04 Objects/objects.json"):
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_bytes(b"{}\n")
    release = _held(tmp_path / "10 BOQ/boq.json")
    try:
        with Store(tmp_path, linger=0.5) as one, Store(tmp_path) as two:
            state = one.read("04 Objects/objects.json")[1]
            one.save({state.path: "[]\n"}, {state.path: state.revision})
            assert two.read(state.path)[0] == b"[]\n"
    finally:
        release()
    end = time.monotonic() + 10
    while (lock := ProjectLock.take(tmp_path)) is None and time.monotonic() < end:
        time.sleep(0.1)
    assert lock is not None, "the service stayed"
    lock.release()


@windows
def test_a_journal_that_cannot_be_removed_undoes_nothing_later(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(store_files, "PATIENCE", 0.1)
    files = ProjectFiles(tmp_path)
    (tmp_path / "a.json").write_bytes(b"a")
    (tmp_path / "b.json").write_bytes(b"b")
    releases = []
    replace = os.replace

    def held(*args):
        if not releases:
            releases.append(_held(tmp_path / store_files._JOURNAL))
        replace(*args)

    monkeypatch.setattr(os, "replace", held)
    files.commit([Change("a.json", None, ANY), Change("b.json", b"B", ANY)], {})
    releases[0]() if releases else None
    assert (tmp_path / store_files._JOURNAL).exists()
    (tmp_path / "a.json").write_bytes(b"a")
    files.recover()
    assert (tmp_path / "a.json").read_bytes() == b"a"
    assert (tmp_path / "b.json").read_bytes() == b"B"


def test_a_save_that_could_not_be_undone_is_finished_by_the_next(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(store_files, "PATIENCE", 0.0)
    files = ProjectFiles(tmp_path)
    for name in "abc":
        (tmp_path / f"{name}.json").write_bytes(name.encode())
    replace, calls = os.replace, []

    def failing(source, target):
        calls.append(Path(target).name)
        if calls in (
            ["a.json", "b.json", "c.json"],
            ["a.json", "b.json", "c.json", "b.json", "a.json"],
        ):
            raise PermissionError(13, "held")
        replace(source, target)

    monkeypatch.setattr(os, "replace", failing)
    changes = [Change(f"{n}.json", n.upper().encode(), ANY) for n in "abc"]
    with pytest.raises(StoreError, match="finished with the next save"):
        files.commit(changes, {})
    monkeypatch.setattr(os, "replace", replace)
    files.commit([Change("d.json", b"D", ANY)], {})
    assert [(tmp_path / f"{n}.json").read_bytes() for n in "abcd"] == [b"A", b"B", b"C", b"D"]
    assert not list(tmp_path.glob("*.saengine-tmp"))


def _half_saved(tmp_path: Path, monkeypatch, undo_fails: BaseException) -> ProjectFiles:
    """Three files saved together, of which the last is refused and the undo fails."""
    files = ProjectFiles(tmp_path)
    for name in "abc":
        (tmp_path / f"{name}.json").write_bytes(name.encode())
    replace, calls = os.replace, []

    def failing(source, target):
        calls.append(target)
        if len(calls) in (3, 5):
            raise PermissionError(13, "held") if len(calls) == 3 else undo_fails
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(store_files, "PATIENCE", 0.0)
        patch.setattr(os, "replace", failing)
        with pytest.raises((StoreError, KeyboardInterrupt)):
            files.commit([Change(f"{n}.json", n.upper().encode(), ANY) for n in "abc"], {})
    return files


def test_a_save_whose_undo_is_cut_off_is_finished(tmp_path: Path, monkeypatch) -> None:
    _half_saved(tmp_path, monkeypatch, KeyboardInterrupt())
    ProjectFiles(tmp_path).recover()
    assert [(tmp_path / f"{n}.json").read_bytes() for n in "abc"] == [b"A", b"B", b"C"]


@windows
def test_a_journal_that_cannot_be_read_is_kept(tmp_path: Path, monkeypatch) -> None:
    files = _half_saved(tmp_path, monkeypatch, PermissionError(13, "held"))
    release = _held(tmp_path / store_files._JOURNAL)
    try:
        monkeypatch.setattr(store_files, "PATIENCE", 0.1)
        with pytest.raises(StoreError, match="earlier save"):
            files.commit([Change("d.json", b"D", ANY)], {})
    finally:
        release()
    files.commit([Change("d.json", b"D", ANY)], {})
    assert [(tmp_path / f"{n}.json").read_bytes() for n in "abcd"] == [b"A", b"B", b"C", b"D"]


@windows
def test_a_save_that_went_through_is_not_reported_as_failed(tmp_path: Path, monkeypatch) -> None:
    files = ProjectFiles(tmp_path)
    replace, releases = os.replace, []

    def then_held(source, target):
        replace(source, target)
        releases.append(_held(Path(target)))

    monkeypatch.setattr(os, "replace", then_held)
    state = files.commit([Change("a.json", b"new", ANY)], {})[1][0]
    releases[0]()
    assert files.read("a.json")[1] == state
