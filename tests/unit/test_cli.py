"""CLI entry-point tests."""

import hashlib
from pathlib import Path

import pytest
from tests.migration_head import HEAD_REVISION

from beatneat import __version__
from beatneat.application.diagnostics import (
    _SUPPORTED_SCHEMA_REVISIONS,
    inspect_application_database,
)
from beatneat.cli import main
from beatneat.config import AppPaths
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database

MIGRATION_DIR = Path(__file__).resolve().parents[2] / "src/beatneat/db/migrations/versions"


@pytest.mark.parametrize("early", [False, True])
def test_interrupt_during_mcp_startup_is_a_quiet_stop(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], early: bool
) -> None:
    from beatneat import __main__

    def interrupt(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    if early:
        monkeypatch.setattr(__main__.InstallationGuard, "capture", interrupt)
    else:
        monkeypatch.setattr("beatneat.cli._run_automation", interrupt)
    entry = __main__.main if early else main
    try:
        status = entry(["automation", "mcp", "--transport", "stdio"])
    except KeyboardInterrupt:
        pytest.fail("The interrupt escaped from MCP startup")
    assert status == 0
    assert capsys.readouterr() == ("", "")


def test_other_commands_do_not_swallow_interrupts(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("beatneat.cli._run_automation", interrupt)
    with pytest.raises(KeyboardInterrupt):
        main(["automation", "api"])


def test_version_flag_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    """The console script can report its version without constructing Qt objects."""
    assert main(["--version"]) == 0

    assert __version__ in capsys.readouterr().out


def test_help_flag_truthfully_describes_writable_desktop_app(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Help text explains the desktop launch role of the command."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    output = capsys.readouterr().out
    assert "Launch the BeatNeat desktop application" in output
    assert "read-only desktop prototype" not in output
    assert "doctor" in output


def test_no_args_delegates_to_desktop_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default command path launches through the Qt bootstrap."""
    from beatneat.ui import app

    monkeypatch.setattr(app, "launch_app", lambda: 42)

    assert main([]) == 42


def test_safe_mode_delegates_with_explicit_fail_closed_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.ui import app

    observed: list[bool] = []
    monkeypatch.setattr(
        app,
        "launch_app",
        lambda *, safe_mode=False: observed.append(safe_mode) or 43,
    )

    assert main(["--safe-mode"]) == 43
    assert observed == [True]


def test_database_backup_cli_reports_digest_without_printing_live_database_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    create_database(paths.database_path).dispose()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))
    output_path = tmp_path / "approved-backup.sqlite3"

    assert main(["database-backup", "--output", str(output_path)]) == 0

    output = capsys.readouterr().out
    assert "database backup: ready" in output
    assert "sha256:" in output
    assert str(paths.database_path) not in output
    assert output_path.is_file()


def test_seed_uat_reports_exact_evidence_and_restart_command(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    root = tmp_path / "mp3-cleaner-uat-cli"

    assert main(["seed-uat", "--root", str(root)]) == 0

    output = capsys.readouterr().out
    assert "Synthetic UAT sandbox: ready" in output
    assert f"root: {root.resolve()}" in output
    assert "Review proposal: ready" in output
    assert "approval: not created" in output
    assert "write authority: not created" in output
    assert f'beatneat launch-uat --root "{root.resolve()}"' in output


def test_launch_uat_requires_completed_marker_and_passes_isolated_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from beatneat.ui import app

    root = tmp_path / "mp3-cleaner-uat-launch"
    assert main(["seed-uat", "--root", str(root)]) == 0
    expected = AppPaths.from_base(root.resolve())
    observed: list[AppPaths] = []

    monkeypatch.setattr(app, "launch_app", lambda *, paths=None: observed.append(paths) or 27)

    assert main(["launch-uat", "--root", str(root)]) == 27
    assert observed == [expected]


def test_launch_uat_rejects_unseeded_root_without_starting_qt(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    from beatneat.ui import app

    root = tmp_path / "mp3-cleaner-uat-unseeded"
    root.mkdir()
    monkeypatch.setattr(app, "launch_app", lambda *, paths=None: pytest.fail("must not launch"))

    assert main(["launch-uat", "--root", str(root)]) == 2
    assert "completed marker" in capsys.readouterr().err


def test_seed_uat_rejects_existing_root_without_modifying_it(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    root = tmp_path / "mp3-cleaner-uat-existing-cli"
    root.mkdir()
    sentinel = root / "preserve.txt"
    sentinel.write_text("owned", encoding="utf-8")

    assert main(["seed-uat", "--root", str(root)]) == 2

    assert "must not already exist" in capsys.readouterr().err
    assert sentinel.read_text(encoding="utf-8") == "owned"


def test_doctor_reports_uninitialized_database_without_creating_files(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Diagnostics remain read-only when application state does not exist yet."""
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    assert main(["doctor"]) == 0

    assert "database: not initialized" in capsys.readouterr().out
    assert not paths.data_dir.exists()


def test_integrity_check_reports_current_revision_without_printing_database_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """A healthy application database reports integrity and its exact schema revision."""
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    create_database(paths.database_path).dispose()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    assert main(["integrity-check"]) == 0

    output = capsys.readouterr().out
    assert "integrity: ok" in output
    assert f"schema revision: {HEAD_REVISION}" in output
    assert str(paths.database_path) not in output


def test_integrity_check_fails_closed_for_corrupt_database(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Corrupt application state returns failure without leaking its filesystem path."""
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    paths.database_path.write_bytes(b"not a sqlite database")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    assert main(["integrity-check"]) == 1

    output = capsys.readouterr().out
    assert "integrity: failed" in output
    assert str(paths.database_path) not in output


def test_doctor_does_not_create_sqlite_sidecars_for_a_closed_wal_database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    connection = sqlite_library.connect(paths.database_path)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES ('0017_review_decision_history')")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        connection.close()
    for suffix in ("-shm", "-wal"):
        paths.database_path.with_name(paths.database_path.name + suffix).unlink(missing_ok=True)
    assert sorted(path.name for path in paths.data_dir.iterdir()) == ["inventory.sqlite3"]
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    assert main(["doctor"]) == 0

    assert sorted(path.name for path in paths.data_dir.iterdir()) == ["inventory.sqlite3"]


def test_diagnostics_reads_committed_live_wal_without_changing_database_files(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "live-wal.sqlite3"
    connection = sqlite_library.connect(database_path)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES ('0015_normalized_provider_caches')")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute(
            "UPDATE alembic_version SET version_num = '0017_review_decision_history'"
        )
        connection.commit()
        tracked = tuple(
            path
            for path in (
                database_path,
                database_path.with_name(database_path.name + "-wal"),
                database_path.with_name(database_path.name + "-shm"),
            )
            if path.exists()
        )
        before = {path: hashlib.sha256(path.read_bytes()).digest() for path in tracked}

        diagnostics = inspect_application_database(database_path)

        after = {path: hashlib.sha256(path.read_bytes()).digest() for path in tracked}
        assert diagnostics.status == "ok"
        assert diagnostics.schema_revision == "0017_review_decision_history"
        assert after == before
    finally:
        connection.close()


def test_integrity_check_fails_without_echoing_malformed_schema_revision(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    malicious_revision = "0017_review_decision_history\nprivate path C:/Music\x1b[2J"
    with sqlite_library.connect(paths.database_path) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES (?)", (malicious_revision,))
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    assert main(["integrity-check"]) == 1

    output = capsys.readouterr().out
    assert output == "integrity: failed\n"
    assert malicious_revision not in output


@pytest.mark.parametrize(
    "revisions",
    [
        ("attacker_valid_but_unknown_revision",),
        ("0017_review_decision_history", "0016_mutation_journal"),
    ],
)
def test_integrity_check_fails_closed_for_unknown_or_ambiguous_schema_revision(
    revisions: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    paths = AppPaths.from_base(tmp_path)
    paths.data_dir.mkdir(parents=True)
    with sqlite_library.connect(paths.database_path) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        connection.executemany(
            "INSERT INTO alembic_version VALUES (?)", ((item,) for item in revisions)
        )
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda _cls: paths))

    assert main(["integrity-check"]) == 1
    assert capsys.readouterr().out == "integrity: failed\n"


def test_diagnostics_supported_revisions_match_packaged_migrations() -> None:
    migration_revisions = {path.stem for path in MIGRATION_DIR.glob("[0-9][0-9][0-9][0-9]_*.py")}

    assert migration_revisions == _SUPPORTED_SCHEMA_REVISIONS
