"""Guided setup uses the same versioned data family as BeatNeat on every platform."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_session,
)


@pytest.mark.parametrize(
    "hazard", ["database", "renamed", "data", "recovery", "music", "live music", "live recovery"]
)
def test_uninstall_refuses_a_custom_program_tree_with_data(tmp_path: Path, hazard: str) -> None:
    from beatneat.installer.layout import Manifest
    from beatneat.installer.planner import plan_uninstall

    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    env = make_environment(sandbox, FakeMachine(sandbox))
    root = sandbox / "My Program"
    nested = root / "custom" / "chosen"
    nested.mkdir(parents=True)
    session = make_session(env, root=root)
    manifest = Manifest(
        root=str(root), python=str(env.python), data_dir=str(env.locations.app_data_dir)
    )
    if hazard == "database":
        (nested / "renamed.sqlite3").write_bytes(b"synthetic database")
    elif hazard == "renamed":
        with closing(sqlite3.connect(nested / "unusual.data")) as connection:
            connection.execute("CREATE TABLE kept(item TEXT)")
    elif hazard == "data":
        manifest.data_dir = str(nested)
    elif hazard == "recovery":
        manifest.recovery_folder = str(nested)
    elif hazard == "music":
        manifest.options["library_folders"] = [str(nested)]
    else:
        database = env.locations.database_path
        database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("CREATE TABLE scan_roots(path TEXT)")
            connection.execute("CREATE TABLE app_settings(key TEXT, value TEXT)")
            if hazard == "live music":
                connection.execute("INSERT INTO scan_roots VALUES (?)", (str(nested),))
            else:
                connection.execute(
                    "INSERT INTO app_settings VALUES ('user-settings-v1', "
                    "json_object('backup_directory', ?))",
                    (str(nested),),
                )
            connection.commit()
    with pytest.raises(ValueError, match="chosen"):
        plan_uninstall(env, session.layout, manifest, system=session.system, remove_user_data=True)
    assert nested.exists()


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_uninstall_without_a_library_does_not_create_one(tmp_path: Path, platform: str) -> None:
    from beatneat.installer.flows import EXIT_OK, run_uninstall
    from beatneat.installer.layout import Manifest

    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    env = make_environment(sandbox, FakeMachine(sandbox, platform=platform), platform=platform)
    session = make_session(env)
    root = session.layout.root
    root.mkdir(parents=True)
    session.layout.marker.touch()
    session.layout.write_manifest(
        Manifest(root=str(root), python=str(env.python), data_dir=str(env.locations.app_data_dir))
    )
    assert run_uninstall(session, remove_user_data=False, remove_tools=False) == EXIT_OK
    assert not root.exists()
    assert all(not family.exists() for family in env.locations.data_families)


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_uninstall_verifies_database_companions_before_reading(tmp_path: Path, suffix: str) -> None:
    from unittest.mock import patch

    from beatneat.data_folders import DataFolderStartupError
    from beatneat.installer import uninstall_data
    from beatneat.installer.layout import Manifest
    from beatneat.installer.planner import plan_uninstall

    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    env = make_environment(sandbox, FakeMachine(sandbox))
    database = env.locations.database_path
    database.parent.mkdir(parents=True)
    database.touch()
    companion = database.with_name(database.name + suffix)
    companion.write_bytes(b"synthetic")
    session = make_session(env)
    root = session.layout.root
    root.mkdir(parents=True)
    manifest = Manifest(root=str(root), python=str(env.python), data_dir=str(database.parent))

    def check(path: Path) -> None:
        if path == companion:
            raise DataFolderStartupError(f"A file was redirected at {companion}.")

    with (
        patch.object(uninstall_data, "verify_file_location", side_effect=check),
        patch.object(uninstall_data.sqlite3, "connect") as opened,
    ):
        with pytest.raises(ValueError, match="redirected"):
            plan_uninstall(
                env, session.layout, manifest, system=session.system, remove_user_data=False
            )
        opened.assert_not_called()
    assert companion.read_bytes() == b"synthetic" and root.is_dir()
