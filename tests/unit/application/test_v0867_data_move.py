"""A local library, the two names it can have, and a person at the desktop."""

from __future__ import annotations

import errno
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path

import pytest
from tests.migration_head import migration_scripts

from beatneat import data_folders, platform_paths
from beatneat.db import sqlite_library
from beatneat.platform_paths import AppPaths

DB = "inventory.sqlite3"
IDENTITY = ".beatneat-library.json"


class Interrupted(BaseException):
    """A stop with no compensation by the mover."""


@pytest.fixture
def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    def paths(name: str) -> AppPaths:
        root = tmp_path / name / "v0"
        return AppPaths(root, root / "cache", root / "logs", root / DB)

    legacy, current = paths("old"), paths("new")
    old, new = legacy.data_dir, current.data_dir
    old.mkdir(parents=True)
    new.parent.mkdir()
    with closing(sqlite_library.connect(old / DB)) as db, db:
        db.executescript(
            "CREATE TABLE alembic_version(version_num TEXT);"
            "CREATE TABLE inventory_records(discovered_at TEXT);"
            "CREATE TABLE app_settings(key TEXT PRIMARY KEY, value TEXT);"
            "INSERT INTO inventory_records VALUES ('2026-12-01');"
        )
        db.execute(
            "INSERT INTO alembic_version VALUES (?)", (migration_scripts().get_current_head(),)
        )
        db.execute(
            "INSERT INTO app_settings VALUES ('database-identity-v1', ?)",
            (json.dumps({"version": 1, "id": "a" * 32}),),
        )
    monkeypatch.setattr(platform_paths, "platform_data_families", lambda: (legacy, current))
    for key in ("_ADMITTED_PATHS", "_MOVED_ROOTS", "_AUTOMATIC_FOLDERS"):
        monkeypatch.setattr(platform_paths, key, None)
    for key in ("_EMPTY_LEGACY", "_HAS_RETAINED_ROOT", "_BLOCKED_OLD_NAME"):
        monkeypatch.setattr(platform_paths, key, False)
    return old, new


def established_library(root: Path) -> None:
    """A real library whose user has already finished the first-start guide."""
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.ui_state_repository import FirstStartRepository

    (root / DB).unlink()
    engine = create_database(root / DB)
    try:
        with create_session_factory(engine)() as session:
            assert FirstStartRepository(session).finish()
            session.commit()
    finally:
        engine.dispose()


def test_round_trip_renames_the_folder_with_later_work_and_no_parent_files(pair):
    from beatneat.application import data_move as move

    old, new = pair
    sibling = old.parent / "private"
    sibling.write_text("unchanged")
    (old / "unclassified").write_bytes(b"all the files")
    before = (old / DB).stat()
    plan = move.preview(old, new)
    assert not plan.back and plan.songs == 1 and not new.exists()
    move.execute(plan)
    assert data_folders.moved_library(old, new)
    assert str(new) in old.read_text(encoding="utf-8")
    assert os.path.samestat(before, (new / DB).stat())
    assert (new / "unclassified").read_bytes() == b"all the files"
    assert sibling.read_text() == "unchanged"
    (new / "written-after").write_bytes(b"new data")
    with closing(sqlite_library.connect(new / DB)) as db, db:
        db.execute("INSERT INTO inventory_records VALUES ('2026-12-03')")
    back = move.preview(old, new)
    assert back.back and back.songs == 2
    move.execute(back)
    assert not new.exists() and (old / "written-after").read_bytes() == b"new data"
    assert move.preview(old, new).songs == 2
    platform_paths.admit_platform_paths(
        platform_paths.platform_data_families()[0], retained_root=False
    )
    assert platform_paths.managed_path(new / "written-after") == old / "written-after"
    assert platform_paths.managed_path(new / ".." / "private") == new / ".." / "private"
    with pytest.raises(data_folders.DataFolderStartupError):
        move.execute(plan)


@pytest.mark.parametrize("back", [False, True])
def test_reader_repairs_an_interruption_between_renames(pair, monkeypatch, back):
    from beatneat.application import data_move as move

    old, new = pair
    if back:
        move.execute(move.preview(old, new))
    initial = ((new if back else old) / DB).read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(move, "_exchange_available", lambda: False)
        publish = move.publish_directory

        def stop_after_first(src, dest):
            publish(src, dest)
            raise Interrupted

        patch.setattr(move, "publish_directory", stop_after_first)
        with pytest.raises(Interrupted):
            move.execute(move.preview(old, new))
    with data_folders.library_reader(old, new):
        assert old.is_file() and data_folders.choose_data_folder(old, new).path == new
        assert (new / DB).read_bytes() == initial
    move.execute(move.preview(old, new))
    assert (old / DB).read_bytes() == initial


def test_linux_pre_exchange_stop_recovers_only_our_text(pair, monkeypatch):
    from beatneat.application import data_move as move

    old, new = pair

    def stop(*_):
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(move, "_exchange_available", lambda: True)
        patch.setattr(move, "_exchange", stop)
        with pytest.raises(Interrupted):
            move.execute(move.preview(old, new))
    assert new.is_file() and (old / DB).is_file()
    with data_folders.library_reader(old, new):
        assert data_folders.choose_data_folder(old, new).path == old
        assert not new.exists()
    new.write_bytes(b"not ours")
    with pytest.raises(data_folders.DataFolderStartupError), data_folders.library_reader(old, new):
        data_folders.choose_data_folder(old, new)
    assert new.read_bytes() == b"not ours"


def test_other_program_starts_in_the_gap_and_neither_library_is_lost(pair, monkeypatch):
    from beatneat.application import data_move as move

    old, new = pair
    initial = (old / DB).read_bytes()
    publish = move.publish_directory

    def compete(src, dest):
        publish(src, dest)
        if dest == new:
            old.mkdir()
            (old / DB).write_bytes(initial)

    monkeypatch.setattr(move, "_exchange_available", lambda: False)
    monkeypatch.setattr(move, "publish_directory", compete)
    with pytest.raises(data_folders.DataFolderStartupError):
        move.execute(move.preview(old, new))
    with pytest.raises(data_folders.FolderChoiceRequired):
        data_folders.choose_data_folder(old, new, desktop=True)
    assert (old / DB).read_bytes() == (new / DB).read_bytes() == initial


@pytest.mark.parametrize(
    "changed",
    [
        "holder",
        "choice",
        "occupied",
        "sidecar",
        "identity",
        "version",
        "file",
        "pending-database-restore.json",
        "pending-database-compaction.json",
        "server-restart-pending.json",
        "hardlink",
        "cancel",
    ],
)
def test_a_preview_cannot_authorize_a_different_start(pair, changed):
    from beatneat.application import data_move as move

    old, new = pair
    plan = move.preview(old, new)
    if changed == "holder":
        with (
            data_folders.library_reader(old, new),
            pytest.raises(data_folders.DataFolderStartupError),
        ):
            move.execute(plan)
        return
    if changed == "choice":
        data_folders.choice_file(old, new).write_bytes(b"legacy")
    elif changed == "occupied":
        new.mkdir()
    elif changed == "sidecar":
        (old / (DB + "-wal")).write_bytes(b"not a clean close")
    elif changed == "identity":
        (old / IDENTITY).write_bytes(b"someone else's file")
    elif changed == "file":
        (old / DB).rename(old / "kept")
        (old / DB).write_bytes((old / "kept").read_bytes())
    elif changed == "version":
        with closing(sqlite_library.connect(old / DB)) as db, db:
            db.execute("UPDATE alembic_version SET version_num='unknown'")
    elif changed == "hardlink":
        (old.parent / "alias").hardlink_to(old / DB)
    elif changed != "cancel":
        (old / changed).write_bytes(b"pending")
    before = {p.name: p.read_bytes() for p in old.iterdir()}
    with pytest.raises(data_folders.DataFolderStartupError):
        move.execute(plan, cancelled=lambda: changed == "cancel")
    assert {p.name: p.read_bytes() for p in old.iterdir()} == before
    assert not (new / DB).exists()


@pytest.mark.parametrize("what", ["text", "link", "identity"])
def test_back_requires_the_same_protection_and_history(pair, what):
    from beatneat.application import data_move as move

    old, new = pair
    move.execute(move.preview(old, new))
    if what == "text":
        old.write_text("unrelated")
    elif what == "link":
        (old.parent / "other").hardlink_to(old)
    else:
        data = json.loads((new / IDENTITY).read_bytes())
        data["id"] = "b" * 32
        (new / IDENTITY).write_text(json.dumps(data), encoding="utf-8")
    before = old.read_bytes()
    with pytest.raises(data_folders.DataFolderStartupError):
        move.preview(old, new)
    assert old.read_bytes() == before
    assert (new / DB).is_file()


@pytest.mark.parametrize("problem", [errno.ENOSPC, errno.ENOTSUP, errno.EXDEV])
def test_no_copy_or_replace_fallback_on_failure(pair, monkeypatch, problem):
    from beatneat.application import data_move as move

    old, new = pair

    def refuse(*_):
        raise OSError(problem, "refused")

    monkeypatch.setattr(move, "_exchange_available", lambda: False)
    monkeypatch.setattr(move, "publish_directory", refuse)
    with pytest.raises(data_folders.DataFolderStartupError):
        move.execute(move.preview(old, new))
    assert (old / DB).is_file() and not new.exists()


@pytest.mark.parametrize("failure", [False, True])
def test_only_a_complete_backup_gets_a_date(pair, tmp_path, failure):
    from beatneat.application import data_move as move

    old, new = pair
    established_library(old)
    contents = b"fixture"
    digest = hashlib.sha256(contents).hexdigest()
    image = old / "reviewed-covers" / "objects" / digest[:2] / digest
    image.parent.mkdir(parents=True)
    image.write_bytes(b"wrong" if failure else contents)
    state = old / "library-deep-checkup-state.json"
    state.write_bytes(b"{}")
    dest = tmp_path / "copies"
    dest.mkdir()
    plan = move.preview(old, new)
    assert not plan.last_backup
    if failure:
        with pytest.raises(data_folders.DataFolderStartupError):
            move.execute(plan, backup_parent=dest)
        assert (old / DB).is_file() and not new.exists()
        assert not move.preview(old, new).last_backup
    else:
        move.execute(plan, backup_parent=dest)
        (backup,) = dest.iterdir()
        assert (backup / DB).is_file()
        assert (backup / image.relative_to(old)).read_bytes() == contents
        assert (backup / state.name).read_bytes() == b"{}"
        assert move.preview(old, new).last_backup


def test_history_undo_after_a_real_move_back_uses_the_verified_bytes(pair, tmp_path):
    from tests.unit.application import test_filename_rename as rename

    from beatneat.application import data_move as move
    from beatneat.db.engine import create_database, create_session_factory

    old, new = pair
    established_library(old)
    move.execute(move.preview(old, new))
    folder = tmp_path / "library"
    folder.mkdir()
    engine = create_database(new / DB)
    try:
        factory = create_session_factory(engine)
        source = rename._seed_track(factory, folder, name="incoming/original.mp3")
        original = source.read_bytes()
        service = rename.FilenameRenameService(factory)
        plan = service.preview(
            (source,),
            naming_template="{title} - {artist}.mp3",
            include_disc_when_single=False,
            backup_root=new / "recovery",
        ).plan
        receipt = service.execute(plan, confirmation_id=plan.plan_id)
    finally:
        engine.dispose()
    move.execute(move.preview(old, new))
    platform_paths.admit_platform_paths(
        platform_paths.platform_data_families()[0], retained_root=False
    )
    engine = create_database(old / DB)
    try:
        service = rename.FilenameRenameService(create_session_factory(engine))
        assert service.undo(receipt.operation_id).backup_paths == receipt.backup_paths
        assert source.read_bytes() == original
    finally:
        engine.dispose()


def test_full_disk_after_renaming_reports_the_actual_folder(pair, monkeypatch):
    from beatneat.application import data_move as move

    old, new = pair
    publish = move.publish_directory

    def fill(src, dest):
        if dest == old:
            raise OSError(errno.ENOSPC, "full")
        publish(src, dest)

    monkeypatch.setattr(move, "_exchange_available", lambda: False)
    monkeypatch.setattr(move, "publish_directory", fill)
    with pytest.raises(data_folders.DataFolderStartupError) as caught:
        move.execute(move.preview(old, new))
    assert str(new) in str(caught.value)
    assert (new / DB).is_file()
    with data_folders.library_reader(old, new):
        assert old.is_file()


@pytest.mark.parametrize("failure", ["drive_full", "short_write", "another_file"])
def test_repairing_the_gap_cannot_publish_incomplete_text_or_replace_a_file(
    pair, monkeypatch, failure
):
    from beatneat.application import data_move as move

    old, new = pair
    move.execute(move.preview(old, new))
    old.unlink()  # The first rename completed but the protective file is missing.
    sync = os.fsync

    def interrupt(fd):
        if failure == "another_file":
            with old.open("xb") as other:
                other.write(b"someone else's file")
        else:
            os.ftruncate(fd, 4)
            if failure == "drive_full":
                raise OSError(errno.ENOSPC, "full")
        sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", interrupt)
        if failure == "another_file":
            with data_folders.library_reader(old, new):
                assert old.read_bytes() == b"someone else's file"
            return
        with (
            pytest.raises(data_folders.DataFolderStartupError),
            data_folders.library_reader(old, new),
        ):
            pytest.fail("incomplete notice published")
    assert not old.exists()
    with data_folders.library_reader(old, new):
        assert data_folders.exact_notice(old, new)
    assert move.preview(old, new).back


def test_a_prepared_but_failed_rename_never_redirects_managed_paths(pair, monkeypatch):
    from beatneat.application import data_move as move

    old, new = pair

    def fail(*_):
        raise OSError(errno.EXDEV, "different drives")

    monkeypatch.setattr(move, "_exchange_available", lambda: False)
    monkeypatch.setattr(move, "publish_directory", fail)
    with pytest.raises(data_folders.DataFolderStartupError):
        move.execute(move.preview(old, new))
    platform_paths.admit_platform_paths(
        platform_paths.platform_data_families()[0], retained_root=False
    )
    assert platform_paths.managed_path(new / "unrelated") == new / "unrelated"


def test_only_an_exact_library_record_authorizes_the_move(pair):
    from beatneat.application import data_move as move

    old, new = pair
    with closing(sqlite_library.connect(old / DB)) as db, db:
        db.execute(
            "UPDATE app_settings SET value=?", (json.dumps({"version": True, "id": "a" * 32}),)
        )
    with pytest.raises(data_folders.DataFolderStartupError):
        move.preview(old, new)


def test_no_nested_backup_or_linked_file(pair, tmp_path):
    from beatneat.application import data_move as move

    old, new = pair
    plan = move.preview(old, new)
    with pytest.raises(data_folders.DataFolderStartupError, match="outside"):
        move.execute(plan, backup_parent=old)
    outside = tmp_path / "elsewhere"
    outside.write_bytes(b"unchanged")
    (old / "list-layouts.json").hardlink_to(outside)
    with pytest.raises(data_folders.DataFolderStartupError):
        move.execute(plan, backup_parent=tmp_path)
    assert outside.read_bytes() == b"unchanged"
    assert not new.exists() and not move.preview(old, new).last_backup
