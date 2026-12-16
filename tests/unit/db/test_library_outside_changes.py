from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from tests.migration_head import migration_scripts

from beatneat.application.scan_service import ScanService
from beatneat.db import repositories
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.scope import OperationScope, ScanRoot

_OLD = 1_750_000_000_000_000_000
_OBSERVED = 1_800_000_000_000_000_000


def test_rescan_observes_changed_snapshots_and_keeps_the_observation_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "outside.sqlite")
    root = tmp_path / "library"
    root.mkdir()
    track = root / "outside.mp3"
    track.write_bytes(b"indexed")
    os.utime(track, ns=(_OLD, _OLD))
    factory = create_session_factory(engine)
    service = ScanService(factory, inspector=lambda _path: {"status": "ok"})
    scope = OperationScope(roots=(ScanRoot(path=root, recursive=True),))

    def observed(path: Path) -> int | None:
        with factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            assert record is not None
            return record.outside_change_observed_at_ns

    try:
        service.scan(scope)
        assert observed(track) is None
        unseen = root / "new.mp3"
        unseen.write_bytes(b"newly discovered")
        track.write_bytes(b"externally changed size")
        os.utime(track, ns=(_OLD, _OLD))
        monkeypatch.setattr(repositories, "time_ns", lambda: _OBSERVED)
        service.scan(scope)
        assert observed(track) == _OBSERVED
        assert observed(unseen) is None

        monkeypatch.setattr(repositories, "time_ns", lambda: _OBSERVED + 1)
        service.scan(scope)
        assert observed(track) == _OBSERVED

        os.utime(track, ns=(_OLD + 1_000, _OLD + 1_000))
        service.scan(scope)
        assert observed(track) == _OBSERVED + 1
    finally:
        engine.dispose()


def test_verified_identity_projection_clears_stale_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "verified.sqlite")
    track = tmp_path / "confirmed.mp3"
    factory = create_session_factory(engine)
    try:
        monkeypatch.setattr(repositories, "time_ns", lambda: _OBSERVED, raising=False)
        with factory.begin() as session:
            inventory = InventoryRepository(session)
            for size in (1, 2):
                record = inventory.upsert_discovered_file(
                    path=track,
                    size_bytes=size,
                    modified_time_ns=_OLD,
                    status="ok",
                    observed_by_scan=True,
                )
            assert record.outside_change_observed_at_ns == _OBSERVED

            for size in (3, 1):
                record = inventory.project_committed_file(
                    source_path=track,
                    target_path=track,
                    size_bytes=size,
                    modified_time_ns=_OLD + size,
                    status="ok",
                )
                assert record.outside_change_observed_at_ns is None
                record = inventory.upsert_discovered_file(
                    path=track,
                    size_bytes=size,
                    modified_time_ns=_OLD + size,
                    status="ok",
                    observed_by_scan=True,
                )
                assert record.outside_change_observed_at_ns is None
    finally:
        engine.dispose()


def test_upserts_without_two_scan_snapshots_do_not_set_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "stat-error.sqlite")
    track = tmp_path / "failed-stat.mp3"
    factory = create_session_factory(engine)
    try:
        monkeypatch.setattr(repositories, "time_ns", lambda: _OBSERVED)
        with factory.begin() as session:
            inventory = InventoryRepository(session)
            for size, mtime, scanned in (
                (0, 0, False),  # The first scan could not stat this path.
                (5, _OLD, True),
                (7, _OLD, False),  # A fingerprint retry refreshed the stored identity.
            ):
                record = inventory.upsert_discovered_file(
                    path=track,
                    size_bytes=size,
                    modified_time_ns=mtime,
                    status="ok",
                    observed_by_scan=scanned,
                )
                assert record.outside_change_observed_at_ns is None
            record = inventory.upsert_discovered_file(
                path=track,
                size_bytes=8,
                modified_time_ns=_OLD,
                status="ok",
                observed_by_scan=True,
            )
            assert record.outside_change_observed_at_ns == _OBSERVED
            inventory.mark_source_unavailable(path=track, reason="Scan did not find the file.")
            record = inventory.upsert_discovered_file(
                path=track,
                size_bytes=9,
                modified_time_ns=_OLD,
                status="ok",
                observed_by_scan=True,
            )
            assert record.outside_change_observed_at_ns is None
    finally:
        engine.dispose()


def test_outside_change_migration_round_trips_existing_inventory(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite"
    engine = create_database(path)
    config = Config()
    scripts = migration_scripts()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    revision = "0130_library_outside_changes"
    previous = "0129_saved_view_indexes"
    assert scripts.get_revision(revision).down_revision == previous
    column = "outside_change_observed_at_ns"
    track = tmp_path / "existing.mp3"
    try:
        with create_session_factory(engine).begin() as session:
            session.add(
                InventoryRecordModel(
                    id=1,
                    path=str(track),
                    normalized_path=str(track),
                    filename=track.name,
                    size_bytes=6,
                    modified_time_ns=7,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )
        engine.dispose()
        command.downgrade(config, previous)
        assert column not in {
            item["name"] for item in sa.inspect(engine).get_columns("inventory_records")
        }
        tables = set(sa.inspect(engine).get_table_names())
        assert {"accuracy_reports", "evidence_confidence_models"} <= tables
        before = (str(track), 6, 7)
        for timestamp in (_OBSERVED, _OBSERVED + 1):
            engine.dispose()
            command.upgrade(config, revision)
            with engine.begin() as connection:
                assert connection.exec_driver_sql(
                    "SELECT path, size_bytes, modified_time_ns, outside_change_observed_at_ns"
                    " FROM inventory_records WHERE id = 1"
                ).one() == (*before, None)
                connection.exec_driver_sql(
                    "UPDATE inventory_records SET outside_change_observed_at_ns = ? WHERE id = 1",
                    (timestamp,),
                )
            engine.dispose()
            command.downgrade(config, previous)
            assert column not in {
                item["name"] for item in sa.inspect(engine).get_columns("inventory_records")
            }
            with engine.connect() as connection:
                assert (
                    connection.exec_driver_sql(
                        "SELECT path, size_bytes, modified_time_ns"
                        " FROM inventory_records WHERE id = 1"
                    ).one()
                    == before
                )
    finally:
        engine.dispose()
