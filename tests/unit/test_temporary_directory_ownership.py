"""Keep temporary test data under a fixture or an explicit cleanup."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from tests.temporary_inventory import temporary_inventory


def _module_members(tree: ast.AST, module: str, member: str) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(
                f"{item.asname or module}.{member}" for item in node.names if item.name == module
            )
        elif isinstance(node, ast.ImportFrom) and node.module == module:
            names.update(item.asname or member for item in node.names if item.name == member)
    return names


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        owner = call.func.value
        if isinstance(owner, ast.Name):
            return f"{owner.id}.{call.func.attr}"
        if (
            isinstance(owner, ast.Call)
            and isinstance(owner.func, ast.Name)
            and owner.func.id == "__import__"
            and len(owner.args) == 1
            and isinstance(owner.args[0], ast.Constant)
            and owner.args[0].value == "tempfile"
        ):
            return f"__import__.{call.func.attr}"
    return ""


def _explicit_cleanup(tree: ast.AST, calls: set[ast.Call]) -> set[ast.Call]:
    removers = _module_members(tree, "shutil", "rmtree")
    cleaned = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", ())
        if not isinstance(body, list):
            continue
        for allocation, use in pairwise(body):
            if (
                not isinstance(allocation, ast.Assign)
                or len(allocation.targets) != 1
                or not isinstance(allocation.targets[0], ast.Name)
                or not isinstance(use, ast.Try)
            ):
                continue
            folder = allocation.targets[0].id
            if any(
                isinstance(statement, ast.Expr)
                and isinstance(removal := statement.value, ast.Call)
                and _call_name(removal) in removers
                and bool(removal.args)
                and isinstance(removal.args[0], ast.Name)
                and removal.args[0].id == folder
                for statement in use.finalbody
            ):
                cleaned.update(call for call in ast.walk(allocation.value) if call in calls)
    return cleaned


def _unowned_allocations(source: str) -> list[int]:
    tree = ast.parse(source)
    names = _module_members(tree, "tempfile", "mkdtemp") | {"__import__.mkdtemp"}
    calls = {
        node for node in ast.walk(tree) if isinstance(node, ast.Call) and _call_name(node) in names
    }
    fixture_paths = {
        call
        for function in ast.walk(tree)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(arg.arg == "tmp_path" for arg in function.args.args)
        for call in ast.walk(function)
        if isinstance(call, ast.Call)
        and call in calls
        and any(
            keyword.arg == "dir"
            and isinstance(keyword.value, ast.Name)
            and keyword.value.id == "tmp_path"
            for keyword in call.keywords
        )
    }
    return sorted(call.lineno for call in calls - _explicit_cleanup(tree, calls) - fixture_paths)


def test_managed_and_unowned_temporary_directories_are_distinguished() -> None:
    source = """\
import tempfile as temp
from tempfile import mkdtemp as make_directory
from shutil import rmtree as remove_directory

def test_managed(tmp_path):
    temp.mkdtemp(dir=tmp_path)
    with temp.TemporaryDirectory(dir=tmp_path):
        pass
    folder = make_directory()
    try:
        pass
    finally:
        remove_directory(folder)

def test_unowned():
    temp.mkdtemp()
    __import__("tempfile").mkdtemp()
"""
    assert _unowned_allocations(source) == [16, 17]


def test_temporary_inventory_closes_and_leaves_no_folder_on_error() -> None:
    with (
        pytest.raises(RuntimeError, match="simulated failure"),
        temporary_inventory() as (folder, factory),
    ):
        with factory() as session:
            session.connection().exec_driver_sql("SELECT 1")
        assert (folder / "inventory.sqlite3").is_file()
        raise RuntimeError("simulated failure")
    assert not folder.exists()


def test_test_sources_own_their_temporary_directories() -> None:
    tests = Path(__file__).resolve().parents[1]
    leaks = []
    for path in sorted(tests.rglob("*.py")):
        source = path.read_text(encoding="utf-8-sig")
        if "mkdtemp" in source:
            leaks.extend(
                f"{path.relative_to(tests)}:{line}" for line in _unowned_allocations(source)
            )
    assert not leaks, "Use tmp_path or TemporaryDirectory, or guarantee cleanup:\n" + "\n".join(
        leaks
    )


@pytest.mark.parametrize("workers", (0, 2))
def test_pytest_reports_unowned_process_temp_directories(tmp_path: Path, workers: int) -> None:
    system_temp = tmp_path / "system-temp"
    system_temp.mkdir()
    (tmp_path / "conftest.py").write_text(
        "from tests.platform_path_isolation import isolate_app_data\n"
        "isolation = isolate_app_data()\n"
        "def pytest_configure(config):\n"
        "    isolation.configure(config)\n",
        encoding="utf-8",
    )
    (tmp_path / "test_probe.py").write_text(
        """\
import os
import subprocess
import sys
import tempfile
from pathlib import Path

def test_clean(tmp_path):
    (tmp_path / "fixture-artifact").mkdir()
    with tempfile.TemporaryDirectory():
        pass

def test_leak():
    (Path(tempfile.gettempdir()) / "unowned-test-folder").mkdir()
    subprocess.run([sys.executable, "-c", "\\n".join((
        "import os, sqlite3, tempfile",
        "from pathlib import Path",
        "from tests.platform_path_isolation import isolate_app_data",
        "isolate_app_data()",
        "folder = Path(tempfile.mkdtemp(prefix='tmp-inventory-'))",
        "db = sqlite3.connect(folder / 'inventory.sqlite3')",
        "db.execute('PRAGMA journal_mode=WAL')",
        "db.execute('CREATE TABLE example (id INTEGER)')",
        "assert (folder / 'inventory.sqlite3-wal').is_file()",
        "assert (folder / 'inventory.sqlite3-shm').is_file()",
        "os._exit(0)",
    ))], check=True)
""",
        encoding="utf-8",
    )
    environment = dict(os.environ)
    environment.update(
        PYTHONPATH=str(Path(__file__).resolve().parents[2]),
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        TEMP=str(system_temp),
        TMP=str(system_temp),
        TMPDIR=str(system_temp),
    )
    environment.pop("PYTEST_ADDOPTS", None)
    environment.pop("MP3_CLEANER_PYTEST_TEMP_ROOT", None)
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if workers:
        args.extend(("-p", "xdist.plugin", "-n", str(workers)))
    args.extend(("--basetemp", str(tmp_path / "fixture-temp")))
    clean = subprocess.run(
        [*args, "test_probe.py::test_clean"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=90,
    )
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert not list(system_temp.iterdir())
    leaked = subprocess.run(
        [*args, "test_probe.py"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=90,
    )
    transcript = leaked.stdout + leaked.stderr
    assert leaked.returncode == 1, transcript
    assert "unowned-test-folder" in transcript
    assert "mp3-cleaner-pytest-" in transcript
    assert "tmp-inventory-" in transcript
    assert "test_probe.py::test_leak" in transcript
    assert not list(system_temp.iterdir())
