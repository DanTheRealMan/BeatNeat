"""The Library check-up invalidates only the affected inventory ranges."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import event, update

from beatneat.application.library_checkup import checkup_due, run_checkup
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel


def test_change_journal_limits_genre_recounts_to_the_changed_range(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    with factory.begin() as session:
        for record_id in (12, 1025, 3073):
            path = tmp_path / f"Track {record_id}.mp3"
            session.add(
                InventoryRecordModel(
                    id=record_id,
                    path=str(path),
                    normalized_path=str(path).casefold(),
                    filename=path.name,
                    size_bytes=100,
                    modified_time_ns=100,
                    status="ok",
                    metadata_state="read",
                    discovered_at=datetime(2026, 11, 25, tzinfo=UTC),
                )
            )

    initial = run_checkup(factory)
    genres = next(item for item in initial["items"] if item["tool"] == "genres")
    assert genres["found"] == 3
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == 1025)
            .values(title="New title")
        )
    assert not checkup_due(factory)

    queries: list[tuple[str, Any]] = []

    def record(_connection: Any, _cursor: Any, sql: str, parameters: Any, *_rest: object) -> None:
        if "inventory_records" in sql and "count(" in sql.casefold():
            queries.append((sql, parameters))

    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).where(InventoryRecordModel.id == 1025).values(genre="Jazz")
        )
    assert checkup_due(factory)
    event.listen(engine, "before_cursor_execute", record)
    try:
        result = run_checkup(factory)["items"]
    finally:
        event.remove(engine, "before_cursor_execute", record)

    refreshed = [item for item in result if not item["reused"]]
    assert [(item["tool"], item["found"]) for item in refreshed] == [("genres", 2)]
    # 0.9.9: one read of the whole Library counts the files that nobody checked.
    ranged = [sql for sql, _parameters in queries if "inventory_records.id >= " in sql]
    assert len(ranged) == 1 and "inventory_records.id < " in ranged[0]
    assert len(queries) == 2
    assert not checkup_due(factory)


def _track(path: Path, record_id: int, **values: Any) -> InventoryRecordModel:
    from beatneat.db.inventory_scope import normalize_path

    return InventoryRecordModel(
        id=record_id,
        path=str(path),
        normalized_path=normalize_path(path),
        filename=path.name,
        size_bytes=100,
        modified_time_ns=100,
        status="ok",
        metadata_state="read",
        discovered_at=datetime(2026, 11, 25, tzinfo=UTC),
        **values,
    )


def test_fingerprint_changes_refresh_both_ranges_and_ignore_unsupported_algorithms(
    tmp_path: Path,
) -> None:
    from beatneat.application.duplicate_service import DuplicateAnalysisService
    from beatneat.db.models import FingerprintModel

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    with factory.begin() as session:
        for identity in (2, 2048):
            session.add(
                FingerprintModel(
                    id=identity,
                    algorithm="chromaprint",
                    algorithm_version="2",
                    duration_ms=3000,
                    fingerprint_payload="synthetic",
                    fingerprint_digest=f"{identity:064x}",
                    generated_at=datetime(2026, 11, 25, tzinfo=UTC),
                )
            )
        session.flush()
        for id_, fingerprint in enumerate((2, 2, 2048, 2048), start=1):
            session.add(
                _track(
                    tmp_path / f"Synthetic {id_}.mp3",
                    id_,
                    fingerprint_state="ready",
                    current_fingerprint_id=fingerprint,
                )
            )

    check = "look_alikes"
    result = run_checkup(factory, checks=[check])["items"][0]
    assert result["found"] == DuplicateAnalysisService(factory).count_groups() == 2
    with factory.begin() as session:
        session.get_one(InventoryRecordModel, 2).current_fingerprint_id = 2048
    result = run_checkup(factory, checks=[check])["items"][0]
    assert not result["reused"]
    assert result["found"] == DuplicateAnalysisService(factory).count_groups() == 1

    with factory.begin() as session:
        session.get_one(FingerprintModel, 2048).algorithm_version = "1"
    result = run_checkup(factory, checks=[check])["items"][0]
    assert not result["reused"]
    assert result["found"] == DuplicateAnalysisService(factory).count_groups() == 0


def test_cover_scope_changes_and_stale_facts_use_the_current_inventory(tmp_path: Path) -> None:
    from sqlalchemy import text

    from beatneat.application.cover_facts import cover_facts_coverage
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.cover_facts import FACTS_VERSION
    from beatneat.domain.library import ScanRoot

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    root = tmp_path / "Chosen"
    with factory.begin() as session:
        session.add_all(
            (
                _track(root / "First.mp3", 11),
                _track(tmp_path / "Outside" / "Second.mp3", 12),
                _track(root / ".Hidden.mp3", 14),
            )
        )
    result = run_checkup(factory, checks=["cover_facts"])["items"][0]
    assert result["found"] == 2
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
    assert run_checkup(factory, checks=["cover_facts"])["items"][0]["found"] == 1

    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
                "facts_version, status, source, read_at) "
                "VALUES (11, 100, 100, :version, 'no_picture', 'read', :read_at)"
            ),
            {"version": FACTS_VERSION, "read_at": "2026-11-25T00:00:00.000000+00:00"},
        )
    coverage = cover_facts_coverage(factory)
    result = run_checkup(factory, checks=["cover_facts"])["items"][0]
    assert result["found"] == coverage.tracks_in_scope - coverage.tracks_with_facts == 0

    with factory.begin() as session:
        session.get_one(InventoryRecordModel, 11).modified_time_ns = 101
    assert run_checkup(factory, checks=["cover_facts"])["items"][0]["found"] == 1


def test_change_during_a_count_is_retained_for_the_next_check(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from beatneat.application import library_checkup

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    with factory.begin() as session:
        session.add_all((_track(tmp_path / "One.mp3", 1), _track(tmp_path / "Two.mp3", 2)))
    assert run_checkup(factory, checks=["genres"])["items"][0]["found"] == 2
    with factory.begin() as session:
        session.get_one(InventoryRecordModel, 1).genre = "Jazz"

    count = library_checkup._count_ranges

    def interleaved(session: Any, key: str, ranges: tuple[int, ...]) -> dict[int, int]:
        result = count(session, key, ranges)
        with factory.begin() as writer:
            writer.get_one(InventoryRecordModel, 2).genre = "Blues"
        return result

    with monkeypatch.context() as scoped:
        scoped.setattr(library_checkup, "_count_ranges", interleaved)
        assert run_checkup(factory, checks=["genres"])["items"][0]["found"] == 1

    assert library_checkup.read_checkup_summary(factory).findings == 2
    result = run_checkup(factory, checks=["genres"])["items"][0]
    assert result["found"] == 0
    assert not result["reused"]
    assert library_checkup.read_checkup_summary(factory).findings == 0


def test_checkup_migration_round_trip_discards_only_derived_counts(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect, text
    from tests.migration_head import migration_scripts

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    head = "0120_checkup_file_changes"
    previous = "0114_plex_music_nfo"
    try:
        with factory.begin() as session:
            session.add(_track(tmp_path / "Synthetic.mp3", 1))
        assert run_checkup(factory, checks=["genres"])["items"][0]["found"] == 1
        engine.dispose()
        command.downgrade(config, previous)
        assert not inspect(engine).has_table("library_checkup_ranges")
        with factory.begin() as session:
            # This revision predates the current inventory model's playlist columns.
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == 1)
                .values(genre="Synthetic genre")
            )
        engine.dispose()
        command.upgrade(config, head)
        with factory() as session:
            assert session.execute(text("PRAGMA foreign_key_check")).all() == []
        result = run_checkup(factory, checks=["genres"])["items"][0]
        assert result["found"] == 0
        assert not result["reused"]
    finally:
        engine.dispose()


def test_full_checkup_counts_changed_files_once_and_retains_deletions(tmp_path: Path) -> None:
    from beatneat.application import library_checkup

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    try:
        with factory.begin() as session:
            session.add_all(_track(tmp_path / f"Track {i}.mp3", i) for i in range(1, 5))
        run_checkup(factory)
        baseline = library_checkup.read_checkup_run_overview(factory)
        assert baseline.finished_at is not None
        assert baseline.scope_tracks == 4
        assert baseline.files_changed == 0

        for size in (300, 400):
            with factory.begin() as session:
                session.get_one(InventoryRecordModel, 1).size_bytes = size
        with factory.begin() as session:
            session.delete(session.get_one(InventoryRecordModel, 2))
            session.get_one(InventoryRecordModel, 3).title = "Changed index text only"
            session.get_one(InventoryRecordModel, 4).status = "unavailable"
        with factory() as session:
            session.get_one(InventoryRecordModel, 3).modified_time_ns = 101
            session.flush()
            session.rollback()
        assert library_checkup.read_checkup_run_overview(factory).files_changed == 3
        run_checkup(factory, checks=["genres"])
        assert library_checkup.read_checkup_run_overview(factory).files_changed == 3
        run_checkup(factory)
        latest = library_checkup.read_checkup_run_overview(factory)
        assert latest.scope_tracks == 2
        assert latest.files_changed == 0
    finally:
        engine.dispose()


def test_checkup_checkpoint_leaves_later_file_changes_pending(tmp_path: Path) -> None:
    from beatneat.application import library_checkup

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    try:
        with factory.begin() as session:
            session.add(_track(tmp_path / "Synthetic.mp3", 1))
        run_checkup(factory)
        initial = library_checkup.read_checkup_run_overview(factory)
        continued = []

        def progress(done: int, total: int, _line: str) -> None:
            if done == total:
                with factory.begin() as session:
                    session.get_one(InventoryRecordModel, 1).size_bytes = 200
            elif done:
                continued.append(done)

        run_checkup(factory, progress=progress, is_cancelled=lambda: bool(continued))
        assert library_checkup.read_checkup_run_overview(factory) == initial
        run_checkup(factory, progress=progress)
        assert library_checkup.read_checkup_run_overview(factory).files_changed == 1
        assert checkup_due(factory)
    finally:
        engine.dispose()
