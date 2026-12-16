"""The SQLite library BeatNeat runs on (0.7.95, db/sqlite_library).

The requirement: "Update SQLite as needed, or when a new version comes out." These tests
prove the library choice (setting ``sqlite_library``: the bundled ``pysqlite3`` or Python's own
``sqlite3``), the safe fallback when the bundled library cannot be imported or fails its
self-test, staged updates and their rollback, and that the database file is the same file for
both libraries: a database (with an un-checkpointed WAL) written by one opens, reads, passes
``integrity_check`` and takes writes in the other, in both directions.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.db import sqlite_library
from beatneat.db.sqlite_library import (
    Bootstrap,
    StagedPackage,
    activate,
    folder_of_database,
    read_bootstrap,
    record_rollback,
    save_library_choice,
    self_test,
    update_bootstrap,
    write_bootstrap,
)

ROOT = Path(__file__).resolve().parents[3]

try:
    import pysqlite3.dbapi2 as _bundled  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - the bundled package is a dependency
    _bundled = None

requires_bundled = pytest.mark.skipif(_bundled is None, reason="pysqlite3 is not installed")


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Forget this process's activation inside the test (restored afterwards)."""

    monkeypatch.delenv(sqlite_library.ENVIRONMENT_VARIABLE, raising=False)
    with sqlite_library.isolated_activation_for_tests():
        yield


def _passing(module: Any) -> sqlite_library.SelfTest:
    return sqlite_library.SelfTest(True, str(getattr(module, "sqlite_version", "")), ())


def _failing(module: Any) -> sqlite_library.SelfTest:
    if module is sqlite3:
        return _passing(module)
    return sqlite_library.SelfTest(False, "3.99.0", (("wal", False),), "wal: journal mode")


# --- the self-test ------------------------------------------------------------------------------


def test_python_sqlite_passes_the_self_test(tmp_path: Path) -> None:
    result = self_test(sqlite3, work_dir=tmp_path)
    assert result.passed, result.failure
    checks = dict(result.checks)
    for name in sqlite_library.REQUIRED_CHECKS:
        assert checks[name] is True
    assert result.sqlite_version == sqlite3.sqlite_version
    assert list(tmp_path.iterdir()) == []  # the temporary WAL database is removed


@requires_bundled
def test_the_bundled_sqlite_passes_the_self_test_and_is_current(tmp_path: Path) -> None:
    result = self_test(_bundled, work_dir=tmp_path)
    assert result.passed, result.failure
    assert sqlite_library.parse_version(result.sqlite_version) >= (3, 53, 0)  # type: ignore[operator]
    assert dict(result.checks)["json1"] is True


def test_a_library_older_than_the_floor_fails_the_self_test() -> None:
    old = SimpleNamespace(
        sqlite_version="3.31.1", sqlite_version_info=(3, 31, 1), connect=sqlite3.connect
    )
    result = self_test(old)
    assert not result.passed
    assert result.failure is not None and result.failure.startswith("version:")


def test_a_library_that_cannot_connect_fails_the_self_test() -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("no")

    broken = SimpleNamespace(sqlite_version="3.53.4", connect=refuse)
    result = self_test(broken)
    assert not result.passed
    assert dict(result.checks).get("json1") is False


# --- the choice -------------------------------------------------------------------------------


@requires_bundled
def test_the_default_is_the_bundled_library(fresh: None, tmp_path: Path) -> None:
    status = activate(tmp_path)
    assert (status.requested, status.requested_source, status.active) == (
        "bundled",
        "default",
        "bundled",
    )
    assert status.module == "pysqlite3.dbapi2"
    assert status.package_location == "environment"
    assert status.sqlite_version == _bundled.sqlite_version
    assert status.python_sqlite_version == sqlite3.sqlite_version
    assert sqlite_library.dbapi() is _bundled
    document = status.document()
    assert document["package"] == "pysqlite3"
    assert document["self_test"]["passed"] is True
    assert document["pending_restart"] is False


def test_the_saved_choice_and_the_environment(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_library_choice(tmp_path, "python")
    status = activate(tmp_path, tester=_passing)
    assert (status.requested, status.requested_source, status.active) == (
        "python",
        "settings_file",
        "python",
    )
    assert sqlite_library.dbapi() is sqlite3
    with sqlite_library.isolated_activation_for_tests():
        monkeypatch.setenv(sqlite_library.ENVIRONMENT_VARIABLE, "bundled")
        status = activate(tmp_path, importer=lambda _staged: sqlite3, tester=_passing)
        assert (status.requested, status.requested_source) == ("bundled", "environment")
        assert status.pending_restart is False


def test_a_changed_choice_applies_at_the_next_start(fresh: None, tmp_path: Path) -> None:
    activate(tmp_path, importer=lambda _staged: sqlite3, tester=_passing)
    save_library_choice(tmp_path, "python")
    document = sqlite_library.current_status_document(tmp_path)
    assert document["requested"] == "bundled"
    assert document["saved_choice"] == "python"
    assert document["pending_restart"] is True


def test_an_import_failure_falls_back_to_python_sqlite(fresh: None, tmp_path: Path) -> None:
    def refuse(_staged: Path | None) -> Any:
        raise ImportError("DLL load failed")

    status = activate(tmp_path, importer=refuse, tester=_passing)
    assert status.requested == "bundled"
    assert status.active == "python"
    assert status.fallback_reason is not None
    assert "could not be imported" in status.fallback_reason
    assert sqlite_library.dbapi() is sqlite3


def test_a_failed_self_test_falls_back_to_python_sqlite(fresh: None, tmp_path: Path) -> None:
    impostor = SimpleNamespace(__name__="pysqlite3.dbapi2", sqlite_version="3.99.0")
    status = activate(tmp_path, importer=lambda _staged: impostor, tester=_failing)
    assert status.active == "python"
    assert status.fallback_reason is not None and "self-test" in status.fallback_reason
    assert sqlite_library.dbapi() is sqlite3


def test_the_activation_is_frozen_for_the_process(fresh: None, tmp_path: Path) -> None:
    first = activate(tmp_path, tester=_passing)
    save_library_choice(tmp_path, "python" if first.active == "bundled" else "bundled")
    assert activate(tmp_path) is first


def test_connect_activates_for_the_database_folder(fresh: None, tmp_path: Path) -> None:
    save_library_choice(tmp_path, "python")
    database = tmp_path / "inventory.sqlite3"
    with sqlite_library.connect(database) as connection:
        connection.execute("CREATE TABLE t (x)")
    assert sqlite_library.status().bootstrap_folder == str(tmp_path)
    assert sqlite_library.status().active == "python"


def test_error_types_cover_both_libraries(fresh: None) -> None:
    impostor_error = type("Error", (Exception,), {})
    impostor = SimpleNamespace(
        __name__="pysqlite3.dbapi2", sqlite_version="3.53.4", Error=impostor_error
    )
    activate(None, importer=lambda _staged: impostor, tester=_passing)
    assert sqlite_library.error_types(OSError) == (OSError, sqlite3.Error, impostor_error)
    assert sqlite_library.database_error_types() == (sqlite3.DatabaseError,)


# --- the bootstrap file -----------------------------------------------------------------------


def test_the_bootstrap_file_round_trips_and_refuses_junk(tmp_path: Path) -> None:
    assert read_bootstrap(tmp_path) == Bootstrap()
    staged = StagedPackage("0.6.2", "pysqlite3-0.6.2", sqlite_version="3.54.1")
    write_bootstrap(tmp_path, Bootstrap(library="bundled", staged=staged))
    loaded = read_bootstrap(tmp_path)
    assert loaded.library == "bundled"
    assert loaded.staged == staged
    path = sqlite_library.bootstrap_path(tmp_path)
    path.write_text('{"format": "something-else"}', encoding="utf-8")
    assert read_bootstrap(tmp_path).problem == "unknown_format"
    path.write_bytes(b"x" * (sqlite_library.MAXIMUM_BOOTSTRAP_BYTES + 1))
    assert read_bootstrap(tmp_path).problem == "oversized"
    with pytest.raises(ValueError, match="sqlite_library"):
        save_library_choice(tmp_path, "newest")


def test_a_staged_directory_must_be_named_after_its_version(tmp_path: Path) -> None:
    document = Bootstrap(staged=StagedPackage("0.6.2", "pysqlite3-0.6.2")).document()
    document["staged"]["directory"] = "../../elsewhere"
    sqlite_library.bootstrap_path(tmp_path).write_text(json.dumps(document), encoding="utf-8")
    assert read_bootstrap(tmp_path).staged is None


@pytest.mark.parametrize(
    ("database", "expected"),
    [
        (":memory:", None),
        ("sqlite://", None),
        ("sqlite:///:memory:", None),
    ],
)
def test_memory_databases_have_no_folder(database: str, expected: object) -> None:
    assert folder_of_database(database) is expected


def test_the_folder_of_a_path_a_url_and_a_uri(tmp_path: Path) -> None:
    from beatneat.db.sqlite_uri import sqlite_file_uri

    database = tmp_path / "data" / "inventory.sqlite3"
    assert folder_of_database(database) == database.parent
    assert folder_of_database(f"sqlite:///{database}") == database.parent
    assert folder_of_database(sqlite_file_uri(database, mode="ro")) == database.parent


# --- staged updates ---------------------------------------------------------------------------


def _stage(folder: Path, version: str) -> Path:
    directory = sqlite_library.staged_root(folder) / f"pysqlite3-{version}"
    (directory / "pysqlite3").mkdir(parents=True)
    update_bootstrap(
        folder,
        lambda current: Bootstrap(
            library=current.library,
            staged=StagedPackage(version, f"pysqlite3-{version}", sqlite_version="3.54.1"),
        ),
    )
    return directory


def test_a_newer_staged_package_is_used_and_confirmed(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_library, "environment_package_version", lambda: "0.6.1")
    directory = _stage(tmp_path, "0.6.2")
    seen: list[Path | None] = []

    def importer(staged: Path | None) -> Any:
        seen.append(staged)
        # The activation was recorded as pending before the import (the crash guard).
        assert read_bootstrap(tmp_path).activation_pending == "0.6.2"
        return SimpleNamespace(__name__="pysqlite3.dbapi2", sqlite_version="3.54.1")

    status = activate(tmp_path, importer=importer, tester=_passing)
    assert seen == [directory]
    assert (status.active, status.package_version, status.package_location) == (
        "bundled",
        "0.6.2",
        "staged",
    )
    assert status.sqlite_version == "3.54.1"
    assert read_bootstrap(tmp_path).activation_pending is None


def test_a_staged_package_no_newer_than_the_environment_is_ignored(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_library, "environment_package_version", lambda: "0.6.2")
    _stage(tmp_path, "0.6.2")
    seen: list[Path | None] = []
    status = activate(
        tmp_path, importer=lambda staged: seen.append(staged) or sqlite3, tester=_passing
    )
    assert seen == [None]
    assert status.package_location == "environment"


def test_a_staged_package_failing_its_self_test_is_rolled_back(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_library, "environment_package_version", lambda: "0.6.1")
    _stage(tmp_path, "0.6.2")
    impostor = SimpleNamespace(__name__="pysqlite3.dbapi2", sqlite_version="3.99.0")
    status = activate(tmp_path, importer=lambda _staged: impostor, tester=_failing)
    assert status.active == "python"  # this process cannot import another copy
    assert status.fallback_reason is not None and "0.6.2" in status.fallback_reason
    bootstrap = read_bootstrap(tmp_path)
    assert bootstrap.staged is None
    assert [item["version"] for item in bootstrap.rollbacks] == ["0.6.2"]
    # The next start uses the environment's package again.
    with sqlite_library.isolated_activation_for_tests():
        seen: list[Path | None] = []
        activate(tmp_path, importer=lambda staged: seen.append(staged) or sqlite3, tester=_passing)
        assert seen == [None]


def test_an_activation_that_never_confirmed_is_withdrawn(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_library, "environment_package_version", lambda: "0.6.1")
    _stage(tmp_path, "0.6.2")
    update_bootstrap(
        tmp_path,
        lambda current: Bootstrap(
            library=current.library, staged=current.staged, activation_pending="0.6.2"
        ),
    )
    seen: list[Path | None] = []
    status = activate(
        tmp_path, importer=lambda staged: seen.append(staged) or sqlite3, tester=_passing
    )
    assert seen == [None]
    assert status.package_location == "environment"
    rollbacks = read_bootstrap(tmp_path).rollbacks
    assert rollbacks[-1]["reason"] == "activation was never confirmed"


def test_a_rollback_restores_the_previous_staged_package(tmp_path: Path) -> None:
    older = StagedPackage("0.6.2", "pysqlite3-0.6.2")
    newer = StagedPackage("0.6.3", "pysqlite3-0.6.3")
    write_bootstrap(tmp_path, Bootstrap(library="bundled", staged=newer, previous=older))
    bootstrap = record_rollback(tmp_path, "0.6.3", "self-test failed")
    assert bootstrap.staged == older
    assert bootstrap.previous is None
    assert bootstrap.library == "bundled"


# --- the same file for both libraries ---------------------------------------------------------

_WRITER = textwrap.dedent(
    """
    import json, os, sys
    from pathlib import Path
    from sqlalchemy import text
    from beatneat.db import sqlite_library
    from beatneat.db.engine import create_database

    database = Path(sys.argv[1])
    value = sys.argv[2]
    engine = create_database(database)
    status = sqlite_library.status()
    with engine.begin() as connection:
        rows = [
            row[0]
            for row in connection.execute(
                text("SELECT value FROM app_settings WHERE key LIKE 'compat-%' ORDER BY key")
            )
        ]
        integrity = connection.execute(text("PRAGMA integrity_check")).scalar_one()
        connection.execute(
            text(
                "INSERT INTO app_settings (key, value, updated_at) "
                "VALUES (:key, :value, '2026-11-01 00:00:00')"
            ),
            {"key": f"compat-{value}", "value": value},
        )
    print(json.dumps({
        "active": status.active,
        "version": status.sqlite_version,
        "rows": rows,
        "integrity": integrity,
        "journal": str(engine.dialect.dbapi.__name__),
    }), flush=True)
    # Leave without a checkpoint: the next process must read this write from the WAL.
    os._exit(0)
    """
)


def _run(database: Path, library: str, value: str) -> dict[str, Any]:
    environment = dict(os.environ)
    environment[sqlite_library.ENVIRONMENT_VARIABLE] = library
    completed = subprocess.run(
        [sys.executable, "-c", _WRITER, str(database), value],
        cwd=str(database.parent),
        env=environment,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    return dict(json.loads(completed.stdout.strip().splitlines()[-1]))


@requires_bundled
@pytest.mark.timeout(600)
def test_the_database_file_is_the_same_for_both_libraries_both_ways(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    wal = database.with_name(database.name + "-wal")

    first = _run(database, "bundled", "one")
    assert first["active"] == "bundled"
    assert first["rows"] == []
    assert wal.is_file() and wal.stat().st_size > 0  # the write sits in the WAL

    second = _run(database, "python", "two")
    assert second["active"] == "python"
    assert second["version"] == sqlite3.sqlite_version
    assert second["version"] != first["version"]
    assert second["rows"] == ["one"]
    assert second["integrity"] == "ok"

    third = _run(database, "bundled", "three")
    assert third["active"] == "bundled"
    assert third["rows"] == ["one", "two"]
    assert third["integrity"] == "ok"

    fourth = _run(database, "python", "four")
    assert fourth["rows"] == ["one", "three", "two"]  # ordered by key
    assert fourth["integrity"] == "ok"
    assert (first["journal"], second["journal"]) == ("pysqlite3.dbapi2", "sqlite3")


def test_unstaged_prewarm_carries_the_selected_folder_into_the_real_activation(
    fresh: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tested: list[Any] = []

    def record_self_test(module: Any) -> sqlite_library.SelfTest:
        tested.append(module)
        return _passing(module)

    monkeypatch.setattr(sqlite_library, "_import_bundled", lambda _folder: sqlite3)
    monkeypatch.setattr(sqlite_library, "self_test", record_self_test)

    sqlite_library.prewarm_unstaged(tmp_path)
    status = activate(tmp_path)

    assert tested == [sqlite3]
    assert status.bootstrap_folder == str(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("staged", [True, False])
def test_unstaged_prewarm_leaves_a_staged_or_malformed_bootstrap_for_admitted_startup(
    fresh: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, staged: bool
) -> None:
    path = sqlite_library.bootstrap_path(tmp_path)
    if staged:
        write_bootstrap(tmp_path, Bootstrap(staged=StagedPackage("9.0", "pysqlite3-9.0")))
    else:
        path.write_text("{malformed", encoding="utf-8")
    original = path.read_bytes()
    monkeypatch.setattr(sqlite_library, "self_test", lambda _module: pytest.fail("ran self-test"))

    sqlite_library.prewarm_unstaged(tmp_path)

    assert path.read_bytes() == original
    assert sqlite_library._ACTIVE is None
