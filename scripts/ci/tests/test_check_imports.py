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
    for name in ("", "library", "report", "soil", "automation", "cli"):
        (root / name).mkdir(parents=True, exist_ok=True)
        (root / name / "__init__.py").write_text("", encoding="utf-8")
    (root / "automation" / "jobs.py").write_text("", encoding="utf-8")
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
    write(package, "soil/a.py", "def f():\n    from saengine.report import x\n")
    write(package, "soil/b.py", "from ..automation import jobs\n")
    write(package, "soil/c.py", "import saengine.report\nfrom saengine import library\n")
    write(package, "soil/d.py", 'import importlib\n\nimportlib.import_module("saengine.report")\n')
    assert rule.wrong_way() == {
        "soil.a -> report",
        "soil.b -> automation.jobs",
        "soil.c -> report",
        "soil.d -> report",
    }


def test_shared_code_and_tools(package):
    write(package, "library/a.py", "from saengine.soil import x\n")
    write(package, "cli/a.py", "from saengine.soil import x\nfrom saengine.report import y\n")
    write(package, "report/a.py", "from saengine.library import x\nfrom . import b\n")
    assert rule.wrong_way() == {"library.a -> soil"}


def test_a_parent_package_counts_too(package, monkeypatch):
    """Importing soil.data.x runs soil/__init__.py: it is another program's all the same."""
    monkeypatch.setitem(rule.OWNERS, "soil.data", "shared")
    (package / "soil" / "data").mkdir()
    write(package, "soil/data/__init__.py", "")
    write(package, "soil/data/x.py", "")
    write(package, "report/a.py", "import saengine.soil.data.x\n")
    assert rule.wrong_way() == {"report.a -> soil"}


def test_the_list_only_gets_shorter(package, capsys):
    write(package, "soil/a.py", "import saengine.report\n")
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
