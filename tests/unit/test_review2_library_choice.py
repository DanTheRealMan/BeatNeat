"""T0866-REVIEW-2, red tests for 05cfedca6 (put into tests/unit/). Invented libraries only."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from beatneat import DATA_FOLDER_NAME, data_folders
from beatneat.automation import playback_bridge
from beatneat.data_folders import DataFolderStartupError, FolderChoiceRequired
from beatneat.db import sqlite_library as sqlite3
from beatneat.db.engine import create_database, register_sqlite_validation_functions

Families = tuple[Path, Path]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("template") / "inventory.sqlite3"
    create_database(path).dispose()
    return path


@pytest.fixture
def families(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Families:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))  # for the playback client
    root = tmp_path / "DanTheRealMan"
    return root / DATA_FOLDER_NAME / "v0", root / "BeatNeat" / "v0"


def _library(template: Path, folder: Path, *, changes: int = 0, settings: str = "") -> Path:
    folder.mkdir(parents=True)
    database = folder / "inventory.sqlite3"
    shutil.copyfile(template, database)
    connection = sqlite3.connect(database)
    register_sqlite_validation_functions(connection)
    connection.create_function(
        "mp3_cleaner_review_artist_spelling_v1", -1, lambda *_: None, deterministic=True
    )
    connection.execute("PRAGMA ignore_check_constraints=ON")
    for number in range(changes):
        columns = connection.execute("PRAGMA table_info(inventory_records)").fetchall()
        row = {
            name: number + 1 if "INT" in kind.upper() else f"{name}-{number}"
            for _, name, kind, required, _, key in columns
            if required or key
        } | {"discovered_at": "2026-12-01 10:00:00"}
        connection.execute(
            f"INSERT INTO inventory_records ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
            list(row.values()),
        )
    if settings:
        columns = connection.execute("PRAGMA table_info(app_settings)").fetchall()
        row = {name: "{}" for _, name, _, required, _, _ in columns if required}
        row |= {"key": "user-settings-v1", "updated_at": settings}
        connection.execute(
            f"INSERT INTO app_settings ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
            list(row.values()),
        )
    connection.commit()
    connection.execute("PRAGMA journal_mode=WAL")
    connection.close()
    return database


def _kill_while_writing(database: Path) -> None:
    code = (
        "import os, sys; from beatneat.db import sqlite_library as sqlite3; "
        "c = sqlite3.connect(sys.argv[1]); "
        "c.execute('CREATE TABLE probe(a)'); c.commit(); os._exit(1)"
    )
    subprocess.run([sys.executable, "-c", code, str(database)], check=False)
    assert Path(f"{database}-wal").stat().st_size > 0


@pytest.mark.parametrize("family", ["old", "new"])
@pytest.mark.parametrize("linked", ["v0", "application"])
def test_a_linked_library_whose_drive_is_away_is_not_a_fresh_installation(
    template: Path, families: Families, tmp_path: Path, linked: str, family: str
) -> None:
    """0.8.65 stops there. 05cfedca6 opens a new empty library, without a word."""
    legacy, current = families
    chosen = legacy if family == "old" else current
    link = chosen if linked == "v0" else chosen.parent
    other_drive = tmp_path / "other drive" / "library"
    _library(template, other_drive / chosen.relative_to(link), changes=5)
    link.parent.mkdir(parents=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(other_drive), str(link))
    else:
        link.symlink_to(other_drive, target_is_directory=True)
    try:
        assert data_folders.choose_data_folder(legacy, current).path == chosen
        other_drive.parent.rename(tmp_path / "unplugged")
        with pytest.raises(DataFolderStartupError, match="drive isn't connected") as problem:
            data_folders.choose_data_folder(legacy, current)
        assert str(other_drive) in str(problem.value)
        with pytest.raises(DataFolderStartupError, match="drive isn't connected"):
            playback_bridge.default_directory()
        assert not (current if family == "old" else legacy).parent.exists()
        assert not data_folders.choice_file(legacy, current).exists()
    finally:
        if sys.platform == "win32":
            link.rmdir()
        else:
            link.unlink()


@pytest.mark.parametrize("without_index", [True, False])
def test_a_killed_program_does_not_block_every_later_start(
    template: Path, families: Families, without_index: bool
) -> None:
    """Nothing runs any more, yet it says "Close other programs using them" at every start."""
    legacy, current = families
    database = _library(template, legacy, changes=5)
    _kill_while_writing(database)
    if without_index:
        Path(f"{database}-shm").unlink(missing_ok=True)
    files = database, Path(f"{database}-wal")
    before = [hashlib.sha256(file.read_bytes()).digest() for file in files]
    _library(template, current)
    assert data_folders.choose_data_folder(legacy, current).path == legacy
    assert before == [hashlib.sha256(file.read_bytes()).digest() for file in files]


def test_after_a_kill_the_person_can_still_choose_between_two_histories(
    template: Path, families: Families
) -> None:
    legacy, current = families
    _kill_while_writing(_library(template, legacy, changes=5))
    _library(template, current, changes=3)
    with pytest.raises(FolderChoiceRequired) as question:
        data_folders.choose_data_folder(legacy, current)
    assert (question.value.legacy.songs, question.value.legacy.reason) == (5, "")


@pytest.mark.parametrize("running", ["legacy", "current"])
def test_the_running_server_does_not_keep_the_desktop_out(
    template: Path, families: Families, running: str
) -> None:
    """The server chose by history at sign-in. The desktop beside it must reach the same answer."""
    legacy, current = families
    selected, other = (legacy, current) if running == "legacy" else (current, legacy)
    database = _library(template, selected, changes=5)
    _library(template, other)
    assert data_folders.choose_data_folder(legacy, current).path == selected  # the server's start
    server = sqlite3.connect(database)
    try:
        server.execute("CREATE TABLE probe(a)")
        server.commit()
        assert data_folders.choose_data_folder(legacy, current).path == selected
    finally:
        server.close()


def test_a_newer_settings_date_never_decides_without_a_word(
    template: Path, families: Families
) -> None:
    """BeatNeat is set up in the morning; someone saves a setting in 0.8.65 in the evening."""
    legacy, current = families
    _library(template, current, settings="2026-12-14 09:00:00")
    _library(template, legacy, settings="2026-12-14 18:00:00")
    try:
        choice = data_folders.choose_data_folder(legacy, current)
    except FolderChoiceRequired:
        return  # Asking is fine.
    assert choice.path == current or choice.notice


@pytest.mark.parametrize("music", ["legacy", "current"])
def test_the_playback_client_follows_the_choice_the_program_makes_by_itself(
    template: Path, families: Families, music: str
) -> None:
    """Its advice "Open BeatNeat once to choose" leads nowhere: BeatNeat asks nothing here."""
    legacy, current = families
    selected, other = (legacy, current) if music == "legacy" else (current, legacy)
    _library(template, selected, changes=5)
    _library(template, other)
    assert data_folders.choose_data_folder(legacy, current).path == selected
    assert playback_bridge.default_directory() == selected.parent
