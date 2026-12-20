"""The folder of the selected library owns the history that Plex may have forgotten."""

from __future__ import annotations

import errno
import shutil
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.application.test_v0867_data_move import DB
from tests.unit.application.test_v0867_data_move import pair as pair

from beatneat import data_folders, platform_paths
from beatneat.application import data_move, data_move_backup, plays_location, update_bootstrap
from beatneat.automation import plex_plays_operations
from beatneat.db.plex_plays import STORE_NAME, PlexPlaysStore
from beatneat.file_locations import DataFolderStartupError
from beatneat.platform_paths import AppPaths


@pytest.fixture
def families(pair: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> tuple[AppPaths, AppPaths]:
    def paths(data: Path) -> AppPaths:
        return AppPaths(data, data.parent / "Cache" / "v0", data.parent / "Logs", data / DB)

    layouts = paths(pair[0]), paths(pair[1])
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: layouts)
    return layouts


def publish(folder: Path, config: str = "known") -> Path:
    store = PlexPlaysStore(folder)
    read = store.open_read(config, "server", "library")
    store.publish(read, tracks=0, outside=0, accounts={}, history_read=True)
    return store.path


@pytest.mark.parametrize("arguments", [[], ["automation", "api"], ["automation", "mcp"]])
def test_first_start_copies_only_the_selected_library_once(families, arguments):
    old, new = families
    legacy = publish(old.cache_dir)
    original = legacy.read_bytes()
    publish(new.cache_dir, "other")
    with update_bootstrap.reader_for_launch(arguments):
        assert update_bootstrap.prepare_launch(arguments)[0]
    target = old.data_dir / STORE_NAME
    assert target.read_bytes() == original and not target.samefile(legacy)
    assert not (new.data_dir / STORE_NAME).exists()
    newer = publish(old.data_dir, "later").read_bytes()
    assert update_bootstrap.prepare_launch(arguments)[0]
    assert target.read_bytes() == newer and legacy.read_bytes() == original


def test_the_service_keeper_uses_the_library_even_without_a_legacy_file(families):
    old, _ = families
    publish(old.data_dir)
    store = plex_plays_operations.keeper(SimpleNamespace(paths=old)).store
    assert store.published("known") is not None
    assert not old.cache_dir.exists()


_INTERRUPT = """
import os, sys
from pathlib import Path
from beatneat.application import plays_location
from beatneat.platform_paths import AppPaths

def interrupt(path):
    if sys.argv[5] == "partial":
        with path.open("r+b") as copy:
            copy.truncate(4096)
    print(path.name, flush=True)
    os._exit(77)

plays_location.verified_plays_copy = interrupt
plays_location.import_legacy_plays(AppPaths(*map(Path, sys.argv[1:5])))
"""


def _interrupted_copy(paths: AppPaths, step: str) -> Path:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _INTERRUPT,
            paths.data_dir,
            paths.cache_dir,
            paths.log_dir,
            paths.database_path,
            step,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 77, result.stderr
    return paths.data_dir / result.stdout.strip()


@pytest.mark.parametrize("step", ["partial", "complete", "target exists", "published by link"])
def test_only_the_interrupted_copy_is_retired_at_the_next_writable_start(families, step):
    old, _ = families
    legacy = publish(old.cache_dir)
    original = legacy.read_bytes()
    stage = _interrupted_copy(old, step)
    assert stage.is_file() and original.startswith(stage.read_bytes())
    lookalike = old.data_dir / (".beatneat-plays-" + "a" * 32)
    lookalike.write_bytes(original)
    target = old.data_dir / STORE_NAME
    if step == "published by link":
        target.hardlink_to(stage)
    expected = publish(old.data_dir, "new").read_bytes() if step == "target exists" else original
    assert update_bootstrap.prepare_launch(["doctor"])[0]
    assert stage.exists()
    assert update_bootstrap.prepare_launch(["automation", "api"])[0]
    assert not stage.exists()
    assert not (old.data_dir / ".beatneat-plays.pending").exists()
    assert target.read_bytes() == expected
    assert lookalike.read_bytes() == legacy.read_bytes() == original


@pytest.mark.parametrize("change", ["replacement", "modified", "linked", "folder"])
def test_recovery_only_retires_the_original_unchanged_copy(families, change):
    old, _ = families
    original = publish(old.cache_dir).read_bytes()
    stage = _interrupted_copy(old, "partial")
    if change == "replacement":
        stage.rename(old.data_dir / "elsewhere")
        stage.write_bytes(original[:4096])
    elif change == "modified":
        stage.write_bytes(b"other")
    elif change == "linked":
        (old.data_dir / "another").hardlink_to(stage)
    else:
        stage.unlink()
        stage.mkdir()
    # A second interruption must no longer point to the file that's changed.
    retry = _interrupted_copy(old, "complete")
    plays_location.import_legacy_plays(old)
    assert not retry.exists()
    if change == "folder":
        assert stage.is_dir()
    else:
        assert stage.read_bytes() == (b"other" if change == "modified" else original[:4096])
    assert (old.data_dir / STORE_NAME).read_bytes() == original


def test_a_second_start_cannot_take_or_retire_a_copy_still_in_progress(families, monkeypatch):
    old, _ = families
    original = publish(old.cache_dir).read_bytes()
    target = old.data_dir / STORE_NAME
    verified = plays_location.verified_plays_copy

    def another_start(stage: Path) -> bool:
        monkeypatch.setattr(plays_location, "verified_plays_copy", verified)
        plays_location.import_legacy_plays(old)
        assert not target.exists()
        assert stage.read_bytes() == original
        return verified(stage)

    monkeypatch.setattr(plays_location, "verified_plays_copy", another_start)
    plays_location.import_legacy_plays(old)
    assert target.read_bytes() == original


def test_the_copy_waits_when_someone_else_takes_its_receipt_name(families, monkeypatch):
    old, _ = families
    original = publish(old.cache_dir).read_bytes()
    note = old.data_dir / ".beatneat-plays.pending"
    stage_file = data_folders._staged_file

    @contextmanager
    def competing(path: Path, payload: bytes):
        with stage_file(path, payload) as stage:
            if path == note:
                note.write_bytes(b"unrelated")
            yield stage

    with monkeypatch.context() as patch:
        patch.setattr(data_folders, "_staged_file", competing)
        plays_location.import_legacy_plays(old)
    target = old.data_dir / STORE_NAME
    assert not target.exists()
    assert note.read_bytes() == b"unrelated"
    note.unlink()
    plays_location.import_legacy_plays(old)
    assert target.read_bytes() == original


@pytest.mark.parametrize(
    "arguments", [["doctor"], ["database-backup"], ["--native-uninstall-check"]]
)
def test_checks_do_not_import(families, arguments):
    old, _ = families
    publish(old.cache_dir)
    assert update_bootstrap.prepare_launch(arguments)[0]
    assert not (old.data_dir / STORE_NAME).exists()


@pytest.mark.parametrize("problem", ["missing", "damaged", "wrong database", "additional link"])
def test_an_unusable_legacy_file_never_blocks_or_seeds_the_library(families, problem):
    old, _ = families
    path = old.cache_dir / STORE_NAME
    path.parent.mkdir(parents=True)
    if problem == "damaged":
        path.write_bytes(b"not a SQLite database")
    elif problem == "wrong database":
        path.write_bytes(old.database_path.read_bytes())
    elif problem == "additional link":
        publish(old.cache_dir)
        (old.cache_dir / "other").hardlink_to(path)
    before = path.read_bytes() if path.exists() else None
    assert update_bootstrap.prepare_launch(["automation", "api"])[0]
    assert not (old.data_dir / STORE_NAME).exists()
    assert (path.read_bytes() if path.exists() else None) == before


def test_after_a_move_never_import_from_a_different_library(families):
    old, new = families
    publish(new.cache_dir, "other")
    data_move.execute(data_move.preview(old.data_dir, new.data_dir))
    assert update_bootstrap.prepare_launch(["automation", "api"])[0]
    assert not (new.data_dir / STORE_NAME).exists()


def test_backup_estimates_and_preserves_the_plays_alongside_the_inventory(families, tmp_path):
    from tests.unit.application.test_v0867_data_move import established_library

    old, new = families
    established_library(old.data_dir)
    plan = data_move.preview(old.data_dir, new.data_dir)
    before = data_move_backup.estimate(plan)
    published = publish(old.data_dir)
    contents = published.read_bytes()
    assert data_move_backup.estimate(plan) == before + len(contents)
    parent = tmp_path / "copies"
    parent.mkdir()
    data_move.execute(plan, backup_parent=parent)
    (backup,) = parent.iterdir()
    assert (backup / STORE_NAME).read_bytes() == contents
    assert (new.data_dir / STORE_NAME).read_bytes() == contents


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_a_backup_never_copies_only_part_of_a_plays_database(families, suffix):
    old, new = families
    published = publish(old.data_dir)
    companion = published.with_name(published.name + suffix)
    companion.write_bytes(b"pending")
    with pytest.raises(data_move.TemporaryMoveError):
        data_move_backup.estimate(data_move.preview(old.data_dir, new.data_dir))
    assert companion.read_bytes() == b"pending"


def test_backup_does_not_admit_a_directory_named_like_a_plays_file(families):
    old, new = families
    impostor = old.data_dir / STORE_NAME
    impostor.mkdir()
    (impostor / "unrelated").write_bytes(b"do not copy")
    with pytest.raises(DataFolderStartupError):
        data_move_backup.estimate(data_move.preview(old.data_dir, new.data_dir))


def test_an_early_backup_estimate_includes_the_legacy_plays_without_importing_them(families):
    old, new = families
    plan = data_move.preview(old.data_dir, new.data_dir)
    before = data_move_backup.estimate(plan)
    legacy = publish(old.cache_dir)
    assert data_move_backup.estimate(plan) == before + legacy.stat().st_size
    assert not (old.data_dir / STORE_NAME).exists()


def test_no_resurrection_after_the_library_copy_was_set_aside(families):
    old, _ = families
    publish(old.cache_dir)
    plays_location.import_legacy_plays(old)
    store = PlexPlaysStore(old.data_dir)
    store.path.write_bytes(b"damaged")
    parked = store.set_aside()
    assert parked and parked.read_bytes() == b"damaged"
    plays_location.import_legacy_plays(old)
    assert not store.path.exists()


def test_a_deferred_copy_must_succeed_before_a_fresh_read_creates_a_store(families):
    old, _ = families
    legacy = publish(old.cache_dir)
    journal = legacy.with_name(legacy.name + "-journal")
    journal.write_bytes(b"still busy")
    assert update_bootstrap.prepare_launch(["automation", "api"])[0]
    store = plex_plays_operations.keeper(SimpleNamespace(paths=old)).store
    assert not store.path.exists()
    with pytest.raises(sqlite3.Error):
        store.claim("reader", 60)
    assert not store.path.exists() and journal.read_bytes() == b"still busy"
    journal.unlink()
    assert store.claim("reader", 60)
    assert store.published("known") is not None


@pytest.mark.parametrize("problem", ["target appeared", "source changed", "stage changed", "full"])
def test_a_race_or_interruption_never_publishes_an_unverified_copy(families, monkeypatch, problem):
    old, _ = families
    legacy = publish(old.cache_dir)
    target = old.data_dir / STORE_NAME
    verified = plays_location.verified_plays_copy
    stages: list[Path] = []

    def interrupt(stage: Path) -> bool:
        assert verified(stage)
        stages.append(stage)
        if problem == "target appeared":
            target.write_bytes(b"winner")
        elif problem == "source changed":
            legacy.rename(legacy.with_suffix(".kept"))
            legacy.write_bytes(b"new")
        elif problem == "stage changed":
            stage.rename(stage.with_suffix(".kept"))
            stage.write_bytes(b"replacement")
        else:
            raise OSError(errno.ENOSPC, "full")
        return True

    monkeypatch.setattr(plays_location, "verified_plays_copy", interrupt)
    plays_location.import_legacy_plays(old)
    (stage,) = stages
    if problem == "target appeared":
        assert target.read_bytes() == b"winner"
    else:
        assert not target.exists()
    if problem == "stage changed":
        assert stage.read_bytes() == b"replacement"
    else:
        assert not stage.exists()
    if problem == "full":
        with pytest.raises(DataFolderStartupError):
            plays_location.import_legacy_plays(old, before_move=True)
        monkeypatch.setattr(plays_location, "verified_plays_copy", verified)
        plays_location.import_legacy_plays(old)
        assert target.read_bytes() == legacy.read_bytes()


@pytest.mark.parametrize("problem", ["full", "busy"])
def test_a_move_can_retry_when_importing_plays_fails(families, monkeypatch, problem):
    old, new = families
    legacy = publish(old.cache_dir)
    contents = legacy.read_bytes()
    plan = data_move.preview(old.data_dir, new.data_dir)

    def refuse(_stage: Path) -> bool:
        if problem == "full":
            raise OSError(errno.ENOSPC, "full")
        raise PermissionError(errno.EACCES, "busy")

    with monkeypatch.context() as patch:
        patch.setattr(plays_location, "verified_plays_copy", refuse)
        patch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=123))
        with pytest.raises(data_move.TemporaryMoveError) as refusal:
            data_move.execute(plan)
    message = str(refusal.value)
    assert "Plex plays" in message
    if problem == "full":
        assert "123 bytes available" in message and f"{len(contents):,} bytes" in message
        assert str(old.data_dir) in message
    else:
        assert "space" not in message
    assert legacy.read_bytes() == contents and not new.data_dir.exists()
    data_move.execute(data_move.preview(old.data_dir, new.data_dir))
    assert (new.data_dir / STORE_NAME).read_bytes() == contents


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
def test_writing_plays_never_changes_a_linked_file(families, suffix):
    old, _ = families
    legacy = publish(old.cache_dir)
    original = legacy.read_bytes()
    store = PlexPlaysStore(old.data_dir)
    target = store.path.with_name(STORE_NAME + suffix)
    target.hardlink_to(legacy)
    with pytest.raises(sqlite3.Error):
        store.claim("someone", 60)
    assert legacy.read_bytes() == original and target.samefile(legacy)


@pytest.mark.parametrize(
    "code",
    [sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL],
)
def test_an_unreadable_staged_copy_does_not_prove_the_old_plays_are_damaged(
    families, monkeypatch, code
):
    old, _ = families
    legacy = publish(old.cache_dir)
    original = legacy.read_bytes()
    connect = sqlite3.connect

    def unavailable(database, *args, **kwargs):
        if ".beatneat-plays-" in str(database):
            error = sqlite3.OperationalError("cannot check this copy")
            error.sqlite_errorcode = code
            raise error
        return connect(database, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", unavailable)
        plays_location.import_legacy_plays(old)
        with pytest.raises(data_move.TemporaryMoveError) as refusal:
            plays_location.import_legacy_plays(old, before_move=True)
        if code == sqlite3.SQLITE_FULL:
            assert f"{len(original):,} bytes" in str(refusal.value)
        assert not (old.data_dir / STORE_NAME).exists()
    assert legacy.read_bytes() == original
    plays_location.import_legacy_plays(old)
    assert (old.data_dir / STORE_NAME).read_bytes() == original
