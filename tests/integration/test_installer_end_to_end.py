"""The guided installer end to end, for real, in a sandbox (0.8.36 part IN).

It installs this checkout with ``uv sync --frozen --offline`` (uv's existing cache; nothing is
downloaded), validates (the version, doctor, the database, Qt, the tools found on this computer,
an automation server on a free port, the launchers and shortcuts), updates to a second local
version, then updates to a third whose extra migration upgrades the database while an injected
validation failure forces the rollback: the second version must be active again and the
database restored to its schema. Then ``rollback`` returns to the first version and
``uninstall`` removes the program but keeps the data. A test credential passed by environment
variable must appear in no file of the sandbox except the fake credential store.

Slow (several ``uv sync`` runs and server starts): it runs in the serial-stateful CI lane
(``installer_end_to_end`` in ``scripts/ci_test_plan.py``) and is marked ``installer_e2e``
(deselect it locally with ``-m "not installer_e2e"``).
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.installer_fixtures import (
    HEAD,
    PROBE_REVISION,
    PROBE_TABLE,
    REPOSITORY_ROOT,
    make_source_version,
)

from beatneat import __version__
from beatneat.installer.bridge import MARKER
from beatneat.installer.environment import (
    install_sandbox_hooks,
    sandbox_environment,
    sandbox_locations,
)
from beatneat.installer.layout import InstallLayout
from beatneat.installer.steps import BOOTSTRAP_CODE

pytestmark = [pytest.mark.installer_e2e, pytest.mark.timeout(2400), pytest.mark.allow_loopback]

SECRET = "E2E-TEST-ACOUSTID-KEY-5f3c9a"


def _later_version(steps: int) -> str:
    """A version newer than the one under test (0.9.0: hard-coded 0.8.98 became older)."""
    major, minor, patch = (int(part) for part in __version__.split(".")[:3])
    return f"{major}.{minor}.{patch + steps}"


def _uv() -> str | None:
    found = shutil.which("uv")
    return os.path.realpath(found) if found else None


def _setup(
    sandbox: Path, uv: str, *arguments: str, faults: str = ""
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "MP3_CLEANER_E2E_ACOUSTID": SECRET, "PYTHONIOENCODING": "utf-8"}
    env.pop("MP3_CLEANER_SETUP_FAULTS", None)
    env.pop("BEATNEAT_SETUP_FAULTS", None)
    if faults:
        env["BEATNEAT_SETUP_FAULTS"] = faults
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            BOOTSTRAP_CODE,
            str(REPOSITORY_ROOT / "src"),
            "--sandbox",
            str(sandbox),
            "--uv",
            uv,
            "--plain",
            *arguments,
        ],
        env=env,
        cwd=str(sandbox),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        check=False,
    )
    with (sandbox / "outputs.log").open("a", encoding="utf-8") as log:
        log.write(f"\n== {' '.join(arguments)} -> {result.returncode}\n{result.stdout}\n")
        log.write(result.stderr + "\n")
    return result


def _status(sandbox: Path, uv: str) -> dict[str, object]:
    result = _setup(sandbox, uv, "status", "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout[result.stdout.index("{") :])


def _revision_and_tables(database: Path) -> tuple[str, set[str]]:
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    return str(revision), tables


def test_fresh_installer_database_check_uses_one_connection(tmp_path: Path) -> None:
    locations = sandbox_locations(tmp_path)
    locations.temp.mkdir(parents=True)
    install_sandbox_hooks(tmp_path)
    check = """
import runpy
import sys
from pathlib import Path

from beatneat.config import AppPaths
from beatneat.db import sqlite_library

database = AppPaths.from_platform().database_path
assert database.resolve() == Path(sys.argv[1]).resolve()
assert not database.exists()
sqlite_library.activate(database.parent)
driver = sqlite_library.dbapi()
original_connect = driver.connect
connections = []

def count_connections(*args, **kwargs):
    connection = original_connect(*args, **kwargs)
    connections.append(connection)
    return connection

driver.connect = count_connections
sys.argv[1:] = ["db-check"]
try:
    runpy.run_module("beatneat.installer.bridge", run_name="__main__")
finally:
    assert len(connections) == 1, f"db-check opened {len(connections)} SQLite connections"
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", check, str(locations.database_path)],
        env=sandbox_environment(tmp_path, locations, os.environ),
        cwd=tmp_path,
        input="{}",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _revision_and_tables(locations.database_path)[0] == HEAD


@pytest.mark.skipif(_uv() is None, reason="uv is not installed")
def test_install_update_failed_update_rollback_and_uninstall(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    uv = _uv()
    assert uv is not None
    retained_root = os.environ.get("MP3_CLEANER_INSTALLER_E2E_ROOT")
    # The installed Qt plugin path includes the sandbox, version and virtual environment.
    # Use a short temporary directory name because Qt can stall at a deep path on Windows.
    base = Path(retained_root) if retained_root else tmp_path_factory.mktemp("setup")
    sandbox = base / "e2e-sandbox"
    sandbox.mkdir(parents=True, exist_ok=False)
    music = sandbox / "music"
    music.mkdir()
    tools = {name: ("use_found" if shutil.which(name) else "skip") for name in ("fpcalc", "ffmpeg")}
    answers = sandbox / "answers.json"
    answers.write_text(
        json.dumps(
            {
                "tools": tools,
                "start_server_at_sign_in": True,
                "library_folders": [str(music)],
                "recovery_folder": str(sandbox / "recovery"),
                "online_lookups": True,
                "credentials_from_env": {"acoustid": "MP3_CLEANER_E2E_ACOUSTID"},
            }
        ),
        encoding="utf-8",
    )
    locations = sandbox_locations(sandbox)
    database = locations.database_path

    installed = _setup(
        sandbox, uv, "--answers", str(answers), "install", "--source", str(REPOSITORY_ROOT)
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "is installed and validated" in installed.stdout
    assert "[FAIL]" not in installed.stdout
    first = _status(sandbox, uv)
    first_id = str(first["active"])
    assert first_id.startswith(__version__ + "-")
    assert _revision_and_tables(database)[0] == HEAD

    second_version, third_version = _later_version(1), _later_version(2)
    second_source = make_source_version(base / "source-second", second_version)
    updated = _setup(sandbox, uv, "--yes", "update", "--source", str(second_source))
    assert updated.returncode == 0, updated.stdout + updated.stderr
    second = _status(sandbox, uv)
    second_id = str(second["active"])
    assert second_id.startswith(second_version + "-") and second["previous"] == first_id

    third_source = make_source_version(base / "source-third", third_version, migration=True)
    failed = _setup(
        sandbox, uv, "--yes", "update", "--source", str(third_source), faults="validate:server"
    )
    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert "Database restored" in failed.stdout
    assert "Setup changes were rolled back" in failed.stdout
    after_failure = _status(sandbox, uv)
    assert after_failure["active"] == second_id and after_failure["previous"] == first_id
    revision, tables = _revision_and_tables(database)
    assert revision == HEAD and PROBE_TABLE not in tables
    versions = sorted(p.name for p in (locations.default_install_root / "versions").iterdir())
    assert versions == sorted([first_id, second_id])
    assert PROBE_REVISION not in json.dumps(after_failure)

    rolled_back = _setup(sandbox, uv, "--yes", "rollback")
    assert rolled_back.returncode == 0, rolled_back.stdout + rolled_back.stderr
    assert _status(sandbox, uv)["active"] == first_id

    uninstalled = _setup(sandbox, uv, "--yes", "uninstall")
    assert uninstalled.returncode == 0, uninstalled.stdout + uninstalled.stderr
    assert not locations.default_install_root.exists()
    assert database.is_file()

    keyring = sandbox / "keyring" / "sandbox-keyring.json"
    assert SECRET in keyring.read_text(encoding="utf-8")
    for path in sandbox.rglob("*"):
        if path.is_file() and path != keyring:
            assert SECRET.encode() not in path.read_bytes(), path


def _bridge(
    sandbox: Path, python: Path | str, command: str, arguments: dict[str, object]
) -> dict[str, object]:
    result = subprocess.run(
        [str(python), "-B", "-m", "beatneat.installer.bridge", command],
        env=sandbox_environment(sandbox, sandbox_locations(sandbox), os.environ),
        cwd=sandbox,
        input=json.dumps(arguments),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    message = next(
        line.removeprefix(MARKER) for line in result.stdout.splitlines() if line.startswith(MARKER)
    )
    payload = json.loads(message)
    assert payload.pop("ok") is True
    return payload


@pytest.fixture
def short_root(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A short folder for the installed versions (0.9.1). Windows loads a DLL only when its path,
    with ".manifest" appended, fits 259 characters: 250 for the path itself. SQLAlchemy's compiled
    parts sit 126 characters below the install folder of a version with add-ons, and pytest's own
    folder put them at 256. A default installation keeps 59 characters to spare."""

    retained_root = os.environ.get("MP3_CLEANER_INSTALLER_E2E_ROOT")
    if retained_root:
        yield Path(retained_root)
        return
    if sys.platform != "win32":
        yield tmp_path_factory.mktemp("addons")
        return
    parent = Path(os.environ.get("SYSTEMDRIVE", "C:") + os.sep) / "Temp"
    parent.mkdir(exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="bn-", dir=parent))
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.skipif(_uv() is None, reason="uv is not installed")
def test_install_with_optional_audio_reuses_frozen_app_data(short_root: Path) -> None:
    uv = _uv()
    assert uv is not None
    sandbox = short_root / "addons-sandbox"
    sandbox.mkdir(parents=True, exist_ok=False)
    locations = sandbox_locations(sandbox)
    locations.temp.mkdir(parents=True)
    install_sandbox_hooks(sandbox)
    music = sandbox / "synthetic-music"
    music.mkdir()
    recovery = sandbox / "synthetic-recovery"
    recovery.mkdir()
    legacy_program = locations.default_install_root.with_name("MP3 Cleaner")
    legacy_program.mkdir(parents=True)
    legacy_exe = legacy_program / "MP3 Cleaner.exe"
    legacy_exe.write_bytes(b"synthetic frozen installation marker")
    database = locations.database_path
    assert not locations.default_install_root.exists()
    _bridge(sandbox, sys.executable, "db-check", {})
    existing = {
        "theme": "light",
        "backup_directory": str(recovery),
        "ffmpeg_executable": str(sandbox / "configured tools" / "ffmpeg"),
    }
    _bridge(
        sandbox, sys.executable, "apply-settings", {"changes": existing, "add_roots": [str(music)]}
    )
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE takeover_probe (value TEXT)")
        connection.execute("INSERT INTO takeover_probe VALUES ('existing synthetic data')")
    answers = sandbox / "answers.json"
    answers.write_text(
        json.dumps({"tools": {"fpcalc": "skip", "ffmpeg": "skip"}}),
        encoding="utf-8",
    )

    result = _setup(
        sandbox,
        uv,
        "--answers",
        str(answers),
        "install",
        "--source",
        str(REPOSITORY_ROOT),
        "--with",
        "audio-analysis",
    )
    if result.returncode == 1 and (
        "No cache entry for: numpy" in result.stdout
        or "numpy was not found in the cache" in result.stdout
    ):
        pytest.skip("the locked audio-analysis wheel is not in the offline uv cache")
    assert result.returncode == 0, result.stdout + result.stderr
    status = _status(sandbox, uv)
    layout = InstallLayout(locations.default_install_root)
    manifest = layout.read_manifest()
    assert manifest is not None
    active = str(status["active"])
    assert manifest.versions[active].extras == ["audio-analysis"]

    python = layout.venv_python(active, sys.platform)
    result = subprocess.run(
        [
            str(python),
            "-I",
            "-c",
            "from beatneat.optional_addons import addon_available; "
            "assert addon_available('audio-analysis')",
        ],
        cwd=sandbox,
        env=sandbox_environment(sandbox, locations, os.environ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _bridge(sandbox, python, "settings-get", {"keys": list(existing)}) == {
        "values": existing,
        "roots": [str(music)],
    }
    assert _revision_and_tables(database)[0] == HEAD
    (backup,) = (locations.token_directory / "setup-backups").glob(
        "*-before-install/inventory.sqlite3"
    )
    for saved_database in (database, backup):
        with closing(sqlite3.connect(f"{saved_database.as_uri()}?mode=ro", uri=True)) as connection:
            assert connection.execute("SELECT value FROM takeover_probe").fetchone() == (
                "existing synthetic data",
            )
    assert legacy_exe.read_bytes() == b"synthetic frozen installation marker"

    modified = _setup(sandbox, uv, "--yes", "modify", "--without", "audio-analysis")
    assert modified.returncode == 0, modified.stdout + modified.stderr
    after = _status(sandbox, uv)
    manifest = layout.read_manifest()
    assert manifest is not None
    updated = str(after["active"])
    assert manifest.versions[updated].extras == []
    assert after["previous"] == active and python.is_file()
    assert _bridge(
        sandbox, layout.venv_python(updated, sys.platform), "settings-get", {"keys": list(existing)}
    ) == {
        "values": existing,
        "roots": [str(music)],
    }
    assert list((locations.token_directory / "setup-backups").glob("*/inventory.sqlite3")) == [
        backup
    ]
