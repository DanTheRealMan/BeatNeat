"""Only invented library roots. Never use the computer's actual application folders."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from beatneat import data_folders
from beatneat import file_locations as folders
from beatneat.data_folders import (
    DataFolderStartupError,
    FolderChoice,
    FolderChoiceRequired,
    choice_file,
    choose_data_folder,
    ensure_data_folder,
    ensure_folder_location,
    remember_data_folder,
    verify_file_location,
)


def test_real_new_and_existing_files_keep_their_bytes(tmp_path: Path) -> None:
    target = tmp_path / "new" / "v0"
    ensure_data_folder(target)
    assert list(target.iterdir()) == []
    database = target / "inventory.sqlite3"
    database.write_bytes(b"preserved")
    verify_file_location(database)
    verify_file_location(target / "absent")
    ensure_data_folder(target)
    assert list(target.iterdir()) == [database]
    assert database.read_bytes() == b"preserved"


def test_a_redirected_probe_leaves_no_files_or_new_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "company" / "new" / "v0"
    seen: list[Path] = []

    def private(fd: int, requested: Path) -> Path:
        assert os.fstat(fd).st_size == 0
        seen.append(requested)
        return tmp_path / "private" / requested.name

    monkeypatch.setattr(folders, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(folders, "_opened_path", private)
    with pytest.raises(
        DataFolderStartupError, match="Open BeatNeat once from the Start menu first"
    ):
        ensure_data_folder(target)
    assert len(seen) == 1 and seen[0].parent == target
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "file", ["inventory.sqlite3", "inventory.sqlite3-wal", "inventory.sqlite3-shm", "connection"]
)
def test_redirected_existing_file_refuses_even_when_new_files_go_to_the_right_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file: str
) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    item = target / file
    item.write_bytes(b"preserved")

    def final(fd: int, requested: Path) -> Path:
        return tmp_path / "private" / file if requested == item else requested

    monkeypatch.setattr(folders, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(folders, "_opened_path", final)
    with pytest.raises(DataFolderStartupError) as failure:
        if file == "connection":
            verify_file_location(item)
        else:
            ensure_data_folder(target)
    assert str(target) in str(failure.value)
    assert str(tmp_path / "private") not in str(failure.value)
    assert list(target.iterdir()) == [item] and item.read_bytes() == b"preserved"


def test_real_database_with_a_redirected_new_neighbor_also_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    database.write_bytes(b"existing")
    monkeypatch.setattr(folders, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(
        folders,
        "_opened_path",
        lambda _fd, path: path if path == database else tmp_path / "private",
    )
    with pytest.raises(DataFolderStartupError):
        ensure_data_folder(tmp_path)
    assert list(tmp_path.iterdir()) == [database]
    assert database.read_bytes() == b"existing"


def test_linked_home_does_not_look_like_package_redirection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "actual"
    home.mkdir()
    alias = tmp_path / "home"
    try:
        alias.symlink_to(home, target_is_directory=True)
    except OSError:
        pytest.skip("Creating a directory link needs a Windows privilege on this host.")
    monkeypatch.setattr(folders, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(folders, "_opened_path", lambda _fd, path: path.resolve())
    ensure_folder_location(alias / "cache")
    assert list((home / "cache").iterdir()) == []


def _paths(root: Path) -> tuple[Path, Path]:
    return root / "legacy" / "v0", root / "current" / "v0"


def _database(folder: Path, *, songs: int = 0, settings: str = "") -> Path:

    folder.mkdir(exist_ok=True, parents=True)
    database = folder / "inventory.sqlite3"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("PRAGMA synchronous=OFF")
        db.executescript(
            "CREATE TABLE inventory_records(id INTEGER PRIMARY KEY, discovered_at DATETIME);"
            "CREATE TABLE app_settings(key TEXT PRIMARY KEY, updated_at DATETIME);"
            "INSERT INTO app_settings VALUES ('database-identity-v1','2090-01-01');"
            "CREATE TABLE operation_runs(id INTEGER); INSERT INTO operation_runs VALUES (1);"
        )
        if settings:
            db.execute("INSERT INTO app_settings VALUES ('user-settings-v1', ?)", (settings,))
        db.executemany(
            "INSERT INTO inventory_records VALUES (?, '2025-04-07 12:00:00')",
            [(i,) for i in range(songs)],
        )
    return database


def _files(root: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_fresh_legacy_and_current_decisions_need_no_database_access(tmp_path: Path) -> None:
    old, new = _paths(tmp_path)
    assert choose_data_folder(old, new) == FolderChoice(new)
    assert not list(tmp_path.iterdir())
    old.mkdir(parents=True)
    assert choose_data_folder(old, new) == FolderChoice(old)
    old.rmdir()
    new.mkdir(parents=True)
    assert choose_data_folder(old, new) == FolderChoice(new)


@pytest.mark.parametrize("old_wins", [False, True])
def test_only_history_is_remembered_even_over_newer_settings(
    tmp_path: Path, old_wins: bool
) -> None:
    old, new = _paths(tmp_path)
    winner, other = (old, new) if old_wins else (new, old)
    _database(winner, songs=1)
    _database(other, settings="2026-03-10")
    before = _files(tmp_path)
    choice = choose_data_folder(old, new)
    assert choice.path == winner and str(other) in choice.notice and str(winner) in choice.notice
    assert all(path.read_bytes() == data for path, data in before.items())
    assert choice.automatic == "one_history"
    assert (
        choice_file(old, new)
        .read_bytes()
        .startswith((b"legacy:one_history:", b"current:one_history:"))
    )
    assert choose_data_folder(old, new) == choice


def test_two_settings_only_libraries_ask_the_desktop_and_leave_other_launchers_on_current(
    tmp_path: Path,
) -> None:
    old, new = _paths(tmp_path)
    _database(old, settings="2025-09-15")
    _database(new, settings="2024-08-14")
    assert choose_data_folder(old, new) == FolderChoice(new)
    assert not choice_file(old, new).exists()
    with pytest.raises(FolderChoiceRequired) as question:
        choose_data_folder(old, new, desktop=True)
    assert "2025-09-15" in question.value.legacy.last_change
    assert "2024-08-14" in question.value.current.last_change
    assert not choice_file(old, new).exists()

    with closing(sqlite3.connect(old / "inventory.sqlite3")) as db, db:
        db.execute("PRAGMA synchronous=OFF")
        db.execute("DELETE FROM app_settings WHERE key='user-settings-v1'")
    assert choose_data_folder(old, new) == FolderChoice(new, automatic="one_settings")
    assert choice_file(old, new).read_bytes().startswith(b"current:one_settings:")


@pytest.mark.parametrize(
    "journal,stamp",
    [
        ("mutation_journal", "updated_at"),
        ("file_transaction_events", "occurred_at"),
        ("duplicate_recovery_events", "occurred_at"),
        ("filename_rename_events", "occurred_at"),
        ("review_decisions", "decided_at"),
        ("reviewer_decision_events", "occurred_at"),
    ],
)
def test_file_and_decision_journals_count_even_after_the_last_song_is_removed(
    tmp_path: Path, journal: str, stamp: str
) -> None:

    old, new = _paths(tmp_path)
    _database(old, songs=2)
    database = _database(new)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("PRAGMA synchronous=OFF")
        db.execute(f"CREATE TABLE {journal}({stamp} DATETIME)")
        db.execute(f"INSERT INTO {journal} VALUES ('2026-01-02 03:04:05')")
    before = _files(tmp_path)
    with pytest.raises(FolderChoiceRequired) as exc:
        choose_data_folder(old, new)
    assert "Open BeatNeat once to choose" in str(exc.value)
    assert str(old) in str(exc.value) and str(new) in str(exc.value)
    assert exc.value.legacy.songs == 2 and "2025-04-07" in exc.value.legacy.last_change
    assert exc.value.current.songs == 0 and "2026-01-02" in exc.value.current.last_change
    assert not exc.value.legacy.reason and not exc.value.current.reason
    assert _files(tmp_path) == before
    remember_data_folder(old, new, new)
    assert choose_data_folder(old, new) == FolderChoice(new)
    assert all(path.read_bytes() == data for path, data in before.items())
    assert len(_files(tmp_path)) == len(before) + 1


@pytest.mark.parametrize("problem", ["corrupt", "unknown", "future", "journal"])
def test_unreadable_is_never_treated_as_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:

    old, new = _paths(tmp_path)
    database = _database(old)
    _database(new, songs=1)
    if problem == "corrupt":
        database.write_bytes(b"unreadable")
    elif problem == "journal":
        database.with_name(database.name + "-" + problem).write_bytes(b"unfinished")
        monkeypatch.setattr(data_folders, "_RETRIES", 0)
    else:
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("PRAGMA synchronous=OFF")
            if problem == "unknown":
                db.execute("DROP TABLE inventory_records")
            else:
                db.executescript(
                    "CREATE TABLE alembic_version(version_num TEXT);"
                    "INSERT INTO alembic_version VALUES ('9999_future_database');"
                )
    before = _files(tmp_path)
    with pytest.raises(FolderChoiceRequired) as exc:
        choose_data_folder(old, new)
    assert exc.value.legacy.reason and exc.value.legacy.songs == -1
    assert exc.value.current.songs == 1
    assert _files(tmp_path) == before


def test_a_saved_choice_only_applies_when_both_folders_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = _paths(tmp_path)
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    remember_data_folder(old, new, old)
    remember_data_folder(old, new, old)
    with pytest.raises(DataFolderStartupError):
        remember_data_folder(old, new, new)
    with pytest.raises(DataFolderStartupError):
        remember_data_folder(old, new, tmp_path)
    assert choose_data_folder(old, new) == FolderChoice(old)
    with monkeypatch.context() as private:
        private.setattr(folders, "_CHECK_FINAL_PATH", True)
        private.setattr(folders, "_opened_path", lambda _fd, path: path.parent / "private")
        with pytest.raises(DataFolderStartupError, match="Start menu"):
            choose_data_folder(old, new)
    old.rmdir()
    assert choose_data_folder(old, new) == FolderChoice(new)
    old.mkdir()
    (marker,) = _files(tmp_path)
    assert marker == choice_file(old, new)
    assert marker.read_bytes() == b"legacy"
    marker.write_bytes(b"../../unexpected\nmalicious text")
    with pytest.raises(DataFolderStartupError) as corrupted:
        choose_data_folder(old, new)
    assert "malicious text" not in str(corrupted.value)


def test_uncheckpointed_history_is_not_invisible_and_the_wal_is_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = _paths(tmp_path)
    database = _database(old)
    _database(new)
    monkeypatch.setattr(data_folders, "_RETRIES", 0)
    with closing(sqlite3.connect(database)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA synchronous=OFF")
        writer.execute("INSERT INTO inventory_records VALUES (42,'2026-10-01')")
        writer.commit()
        # The committed inventory exists only in this writer's WAL. A read-only
        # connection may update its shared index, but never the main file or frames.
        files = (database, database.with_name(database.name + "-wal"))
        before = [path.read_bytes() for path in files]
        assert choose_data_folder(old, new).path == old
        assert [path.read_bytes() for path in files] == before
    assert choose_data_folder(old, new).path == old
    assert not database.with_name(database.name + "-shm").exists()
    assert not database.with_name(database.name + "-wal").exists()


def test_busy_library_is_retried_and_never_chosen_as_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Timer

    old, new = _paths(tmp_path)
    database = _database(old, songs=1)
    _database(new)
    with closing(sqlite3.connect(database, check_same_thread=False)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        with monkeypatch.context() as immediate:
            immediate.setattr(data_folders, "_RETRIES", 0)
            with pytest.raises(FolderChoiceRequired) as blocked:
                choose_data_folder(old, new)
            assert blocked.value.legacy.reason
        release = Timer(0.1, writer.rollback)
        release.start()
        try:
            assert choose_data_folder(old, new).path == old
        finally:
            release.join()


def test_failed_choice_publication_leaves_both_folders_and_no_private_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = _paths(tmp_path)
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    monkeypatch.setattr(folders, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(folders, "_opened_path", lambda _fd, path: path.parent / "private")
    with pytest.raises(DataFolderStartupError, match="Start menu"):
        remember_data_folder(old, new, old)
    assert not _files(tmp_path)


def test_two_concurrent_answers_keep_exactly_one_choice(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    old, new = _paths(tmp_path)
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = {
            folder: pool.submit(remember_data_folder, old, new, folder) for folder in (old, new)
        }
    choice = choose_data_folder(old, new)
    assert calls[choice.path].result() is None
    loser = new if choice.path == old else old
    with pytest.raises(DataFolderStartupError):
        calls[loser].result()
    assert list(_files(tmp_path)) == [choice_file(old, new)]


def test_a_file_at_the_old_folder_name_needs_a_real_current_database(
    tmp_path: Path,
) -> None:
    old, new = _paths(tmp_path)
    old.parent.mkdir()
    old.write_text("The old folder is no longer in use.", encoding="utf-8")
    before = _files(tmp_path)
    with pytest.raises(DataFolderStartupError):
        choose_data_folder(old, new)
    assert not new.exists()
    new.mkdir(parents=True)
    with pytest.raises(DataFolderStartupError):
        choose_data_folder(old, new)
    assert _files(tmp_path) == before
    database = _database(new, songs=1)
    assert choose_data_folder(old, new) == FolderChoice(new, blocked_old_name=True)
    remember_data_folder(old, new, new)
    assert choose_data_folder(old, new) == FolderChoice(new, blocked_old_name=True)
    database.unlink()
    with pytest.raises(DataFolderStartupError):
        choose_data_folder(old, new)
    assert old.read_bytes() == before[old]


def test_a_single_remaining_library_overrides_a_stale_choice(
    tmp_path: Path,
) -> None:
    old, new = _paths(tmp_path)
    old.mkdir(parents=True)
    remember_data_folder(old, new, old)
    old.rmdir()
    old.write_bytes(b"blocked")
    _database(new, songs=1)
    before = _files(tmp_path)
    assert choose_data_folder(old, new) == FolderChoice(new, blocked_old_name=True)
    assert _files(tmp_path) == before


def test_migrated_database_defaults_do_not_count_as_user_changes(
    tmp_path: Path, current_schema_template: Path
) -> None:
    from shutil import copyfile

    old, new = _paths(tmp_path)
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    database = old / "inventory.sqlite3"
    copyfile(current_schema_template, database)
    original = _files(tmp_path)
    # Inspect first. An actual launch now remembers even the empty default, so
    # the subsequent settings check would otherwise read that saved choice.
    assert choose_data_folder(old, new, remember=False) == FolderChoice(
        new, automatic="one_settings"
    )
    assert _files(tmp_path) == original
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("PRAGMA synchronous=OFF")
        db.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
            ("user-settings-v1", "{}", "2026-01-01"),
        )
    after_settings = _files(tmp_path)
    assert choose_data_folder(old, new) == FolderChoice(old, automatic="one_settings")
    assert all(path.read_bytes() == data for path, data in after_settings.items())


def test_dos_directory_aliases_can_expand_but_cannot_hide_a_private_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = tmp_path / "MUSICF~1" / "test" / "inventory.sqlite3"
    actual = tmp_path / "music folder" / "test" / "inventory.sqlite3"
    monkeypatch.setattr(folders, "_CHECK_FINAL_PATH", True)
    monkeypatch.setattr(folders, "_opened_path", lambda _fd, _path: actual)
    monkeypatch.setattr(folders, "_long_name", lambda _path: actual.parent)
    folders._verify_open(0, requested)
    private = tmp_path / "private" / "music folder" / "test" / "inventory.sqlite3"
    monkeypatch.setattr(folders, "_opened_path", lambda _fd, _path: private)
    monkeypatch.setattr(folders, "_long_name", lambda _path: private.parent)
    with pytest.raises(DataFolderStartupError, match="Start menu"):
        folders._verify_open(0, requested)
