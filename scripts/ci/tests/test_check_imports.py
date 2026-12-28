"""Tests of the import rule (scripts/ci/check_imports.py).

python -m pytest -q scripts/ci/tests
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check_imports.py"
spec = importlib.util.spec_from_file_location("check_imports", SCRIPT)
rule = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rule)


@pytest.fixture
def package(tmp_path, monkeypatch):
    """A small package, and a baseline of its own."""
    root = tmp_path / "saengine"
    for name in ("", "library", "fem", "soil", "actions", "cli"):
        (root / name).mkdir(parents=True, exist_ok=True)
        (root / name / "__init__.py").write_text("", encoding="utf-8")
    (root / "actions" / "jobs.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(rule, "PACKAGE", root)
    monkeypatch.setattr(rule, "BASELINE", tmp_path / "baseline.json")
    monkeypatch.setattr(rule.wrong_way, "__defaults__", (root,))
    return root


def write(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text, encoding="utf-8")


def test_owner_takes_the_longest_prefix():
    assert rule.owner("features.fem_charts") == "fem"
    assert rule.owner("features.mep_fire_dampers") == "fire"
    assert rule.owner("features.mep_clash") == "coordination"
    assert rule.owner("features.bindings") == "shared"
    assert rule.owner("") == "shared"
    with pytest.raises(rule.UnknownModule):
        rule.owner("newpackage.module")


def test_finds_every_form_of_import(package):
    write(package, "soil/a.py", "def f():\n    from saengine.fem import x\n")
    write(package, "soil/b.py", "from ..actions import jobs\n")
    write(package, "soil/c.py", "import saengine.fem\nfrom saengine import library\n")
    assert rule.wrong_way() == {"soil.a -> fem", "soil.b -> actions.jobs", "soil.c -> fem"}


def test_shared_code_and_tools(package):
    write(package, "library/a.py", "from saengine.soil import x\n")
    write(package, "cli/a.py", "from saengine.soil import x\nfrom saengine.fem import y\n")
    write(package, "fem/a.py", "from saengine.library import x\nfrom . import b\n")
    assert rule.wrong_way() == {"library.a -> soil"}


def test_the_list_only_gets_shorter(package, capsys):
    write(package, "soil/a.py", "import saengine.fem\n")
    assert rule.main([]) == 1  # new
    assert rule.main(["--update"]) == 1  # --update does not let it in
    assert rule.main(["--accept-new"]) == 0
    assert rule.main([]) == 0
    write(package, "soil/a.py", "")
    assert rule.main([]) == 1  # repaired, still listed
    assert rule.main(["--update"]) == 0
    assert json.loads(rule.BASELINE.read_text(encoding="utf-8")) == []


def test_unknown_package_fails(package, capsys):
    (package / "newpackage").mkdir()
    write(package, "newpackage/a.py", "")
    assert rule.main([]) == 1
    assert "belongs to no program" in capsys.readouterr().out
