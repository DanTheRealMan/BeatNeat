from pathlib import Path

import pytest
from tests.migration_head import migration_scripts

from beatneat.application import data_cutover
from beatneat.application.data_cutover import DataFolderCutover
from beatneat.application.data_cutover_copy import CutoverCancelled
from beatneat.application.data_cutover_state import (
    CutoverBlocked,
    CutoverLayout,
    CutoverPhase,
    CutoverStore,
)
from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.db import sqlite_library
from beatneat.platform_paths import AppPaths


def _cutover(tmp_path: Path, *, external: bool = False) -> DataFolderCutover:
    old = AppPaths.from_base(tmp_path / "old")
    new = AppPaths.from_base(tmp_path / "new")
    layout = (
        CutoverLayout.with_database(old, new, tmp_path / "external.sqlite3")
        if external
        else CutoverLayout(old, new)
    )
    old.data_dir.mkdir(parents=True)
    with sqlite_library.connect(layout.legacy.database_path) as connection:
        connection.executescript(
            "CREATE TABLE alembic_version (version_num);"
            "CREATE TABLE mutation_journal (id INTEGER PRIMARY KEY);"
            "INSERT INTO mutation_journal VALUES (1), (2);"
        )
        connection.execute(
            "INSERT INTO alembic_version VALUES (?)", (migration_scripts().get_current_head(),)
        )
    connection.close()
    (old.data_dir / "list-layouts.json").write_text("{}", encoding="utf-8")
    return DataFolderCutover(CutoverStore(layout))


def test_verified_move_keeps_the_old_copy_and_can_roll_back_before_writes(tmp_path: Path) -> None:
    cutover = _cutover(tmp_path)
    old, new = cutover.store.layout.legacy, cutover.store.layout.beatneat
    original = old.database_path.read_bytes()

    assert cutover.prepare(admit_writes=False) == new
    assert new.database_path.is_file()
    assert old.database_path.read_bytes() == original
    assert (new.data_dir / "list-layouts.json").read_text(encoding="utf-8") == "{}"
    assert UpgradeReservationStore(old.data_dir).pending()
    assert cutover.store.read().phase == CutoverPhase.READY
    assert cutover.rollback() == old
    assert cutover.store.select() == old
    assert new.database_path.is_file()
    assert not UpgradeReservationStore(old.data_dir).pending()


def test_external_database_is_never_moved_and_rollback_after_admission_refuses(
    tmp_path: Path,
) -> None:
    cutover = _cutover(tmp_path, external=True)
    old, new = cutover.store.layout.legacy, cutover.store.layout.beatneat
    original = old.database_path.read_bytes()
    assert cutover.prepare() == new
    assert new.database_path == old.database_path
    assert new.database_path.read_bytes() == original
    assert not (new.data_dir / "inventory.sqlite3").exists()
    assert cutover.store.read().phase == CutoverPhase.WRITING
    with pytest.raises(CutoverBlocked, match="new history"):
        cutover.rollback()
    assert UpgradeReservationStore(old.data_dir).pending()


def test_cancel_discards_only_the_owned_stage_and_reopens_old_admission(tmp_path: Path) -> None:
    cutover = _cutover(tmp_path)
    old, new = cutover.store.layout.legacy, cutover.store.layout.beatneat
    cancelled = False

    def progress(phase: str, done: int, total: int | None) -> None:
        nonlocal cancelled
        if phase == "copying":
            cancelled = True

    with pytest.raises(CutoverCancelled):
        cutover.prepare(progress=progress, cancelled=lambda: cancelled)
    assert old.database_path.is_file()
    assert not new.data_dir.exists()
    assert not UpgradeReservationStore(old.data_dir).pending()
    assert cutover.store.read() is None


def test_resume_after_directory_promotion_uses_exact_verified_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cutover = _cutover(tmp_path)
    publisher = data_cutover.publish_directory

    class Interrupted(BaseException):
        pass

    def publish_then_interrupt(stage: Path, target: Path) -> None:
        publisher(stage, target)
        raise Interrupted()

    with monkeypatch.context() as patch:
        patch.setattr(data_cutover, "publish_directory", publish_then_interrupt)
        with pytest.raises(Interrupted):
            cutover.prepare(admit_writes=False)
    assert cutover.store.read().phase == CutoverPhase.PROMOTING
    assert cutover.prepare(admit_writes=False) == cutover.store.layout.beatneat
    assert cutover.store.read().phase == CutoverPhase.READY


def test_missing_reviewed_cover_blocks_publication_and_preserves_original(tmp_path: Path) -> None:
    cutover = _cutover(tmp_path)
    root = cutover.layout.legacy.data_dir / "reviewed-covers"
    root.mkdir()
    missing = "a" * 64
    (root / "index-v1.json").write_text(
        f'{{"schema_version":1,"entries":{{"{missing}":{{}}}},"pins":{{}}}}',
        encoding="utf-8",
    )
    with pytest.raises(CutoverBlocked, match="reviewed cover does not have"):
        cutover.prepare()
    assert (root / "index-v1.json").is_file()
    assert not cutover.layout.beatneat.data_dir.exists()
    assert not UpgradeReservationStore(cutover.layout.legacy.data_dir).pending()


@pytest.mark.migration_round_trip
def test_upgrades_only_the_staged_database(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config

    from beatneat.db.engine import create_database

    old = AppPaths.from_base(tmp_path / "old")
    new = AppPaths.from_base(tmp_path / "new")
    old.data_dir.mkdir(parents=True)
    create_database(old.database_path).dispose()
    script = migration_scripts()
    head = script.get_current_head()
    assert head is not None
    revision = script.get_revision(head)
    assert revision is not None and isinstance(revision.down_revision, str)
    original_revision = revision.down_revision
    config = Config()
    config.set_main_option("script_location", str(script.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{old.database_path.as_posix()}")
    command.downgrade(config, original_revision)

    cutover = DataFolderCutover(CutoverStore(CutoverLayout(old, new)))
    selected = cutover.prepare(admit_writes=False)
    assert selected == new
    for database, expected in ((old.database_path, original_revision), (new.database_path, head)):
        connection = sqlite_library.connect(database)
        try:
            assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
                expected,
            )
        finally:
            connection.close()


def test_a_destination_appearing_during_publication_is_never_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cutover = _cutover(tmp_path)
    publisher = data_cutover.publish_directory

    def occupy_then_publish(stage: Path, target: Path) -> None:
        target.mkdir()
        (target / "unrelated.txt").write_bytes(b"keep these bytes")
        publisher(stage, target)

    monkeypatch.setattr(data_cutover, "publish_directory", occupy_then_publish)
    with pytest.raises(CutoverBlocked, match="already exists"):
        cutover.prepare()
    original = cutover.layout.legacy
    target = cutover.layout.beatneat.data_dir
    assert original.database_path.is_file()
    assert (target / "unrelated.txt").read_bytes() == b"keep these bytes"
    assert cutover.store.read().phase == CutoverPhase.PROMOTING
    assert UpgradeReservationStore(original.data_dir).pending()
    with pytest.raises(CutoverBlocked, match="already exists"):
        cutover.prepare()
