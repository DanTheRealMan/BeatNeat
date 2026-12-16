"""Guided setup uses the same versioned data family as BeatNeat on every platform."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import patch

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
)

from beatneat.installer import steps, validation
from beatneat.installer.environment import InstallerEnvironment, sandbox_locations
from beatneat.installer.flows import (
    EXIT_OK,
    EXIT_REFUSED,
    run_install,
    run_repair,
    run_rollback,
    run_uninstall,
    run_update,
)
from beatneat.installer.options import InstallOptions


def _source(root: Path, version: str, *, supported: bool = True) -> Path:
    source = make_minimal_source(root, version)
    helper = source / "src" / "beatneat" / "data_folders.py"
    if supported:
        helper.touch()
    else:
        helper.unlink(missing_ok=True)
    return source


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
@pytest.mark.parametrize("legacy", [False, True])
def test_guided_lifecycle_keeps_the_selected_family(
    tmp_path: Path, platform: str, legacy: bool
) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    parent = sandbox_locations(sandbox, platform).app_data_dir.parent.parent
    selected = parent / ("MP3 Cleaner" if legacy else "BeatNeat") / "v0"
    if legacy:
        selected.mkdir(parents=True)
    machine = FakeMachine(sandbox, platform=platform)
    env = make_environment(sandbox, machine, platform=platform)
    assert env.locations.app_data_dir == selected
    options = InstallOptions(desktop=False, cli=True, add_to_path=True)
    with (
        patch.object(steps, "health", machine.health),
        patch.object(validation, "health", machine.health),
        patch.object(validation, "free_port", return_value=1),
    ):
        session = make_session(env)
        assert run_install(session, options, source=_source(sandbox / "one", "0.8.66")) == EXIT_OK
        assert env.locations.database_path.is_file()
        assert (
            run_update(make_session(env), source_spec=str(_source(sandbox / "two", "0.8.67")))
            == EXIT_OK
        )
        assert run_repair(make_session(env), resync=True) == EXIT_OK
        assert run_rollback(make_session(env)) == EXIT_OK
        if not legacy:
            _check_downgrade_refusal(sandbox, env)
        assert (
            run_uninstall(make_session(env), remove_user_data=False, remove_tools=False) == EXIT_OK
        )
        assert env.locations.database_path.is_file()
    assert not (parent / ("BeatNeat" if legacy else "MP3 Cleaner") / "v0").exists()


def _check_downgrade_refusal(sandbox: Path, env: InstallerEnvironment) -> None:
    out = io.StringIO()
    session = make_session(env, out=out)
    before = session.layout.read_pointer()
    source = _source(sandbox / "old", "0.8.65", supported=False)
    assert run_update(session, source_spec=str(source), allow_downgrade=True) == EXIT_REFUSED
    assert "BeatNeat" in out.getvalue() and "folder" in out.getvalue()
    assert session.layout.read_pointer() == before
    manifest = session.layout.read_manifest()
    assert manifest is not None and manifest.previous
    previous = session.layout.version_dir(manifest.previous)
    (previous / "src" / "beatneat" / "data_folders.py").unlink()
    manifest.versions[manifest.previous].version = "0.8.65"
    session.layout.write_manifest(manifest)
    with patch("beatneat.installer.flows.AppVersion") as old:
        assert run_rollback(make_session(env)) == EXIT_REFUSED
        old.assert_not_called()
    assert session.layout.read_pointer() == before


def test_setup_checks_the_database_and_connection_files_before_use(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from beatneat.data_folders import DataFolderStartupError
    from beatneat.installer.data_safety import prepare_database_folder

    locations = sandbox_locations(tmp_path, "win32")
    error = DataFolderStartupError("Open BeatNeat once from the Start menu first.")
    with patch("beatneat.installer.data_safety.ensure_data_folder", side_effect=error) as prove:
        with pytest.raises(DataFolderStartupError, match="Start menu"):
            prepare_database_folder(locations)
        prove.assert_called_once_with(locations.app_data_dir)
    assert not locations.database_path.exists()
    context = Mock(env=SimpleNamespace(locations=locations))
    with patch.object(steps, "verify_file_location", side_effect=error) as verify:
        with pytest.raises(DataFolderStartupError, match="Start menu"):
            steps.read_connection(context)
        verify.assert_called_once_with(locations.token_directory / steps.SERVER_CONNECTION_FILE)
    assert not locations.app_data_dir.exists()
