"""Read-only collection cohort service integration."""

from pathlib import Path

import pytest
from sqlalchemy import text

from beatneat.application.cohort_service import AlbumCohortScope, CollectionCohortService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository


def test_collection_cohort_service_groups_inventory_without_persistence(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        for track in range(1, 4):
            path = tmp_path / "The Band" / "Test Album" / f"{track:02d}.mp3"
            repository.upsert_discovered_file(
                path=path,
                size_bytes=1000 + track,
                modified_time_ns=2000 + track,
                status="ok",
            )
            repository.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=f"Song {track}",
                artist="The Band",
                album="Test Album",
                album_artist="The Band",
                track_number=track,
                track_total=3 if track < 3 else None,
                disc_number=1,
                disc_total=1,
                year=2001,
                date="2001",
                genre="Rock",
                artwork_count=0,
                duration_seconds=180.0,
                bitrate=320000,
                sample_rate=44100,
                channels=2,
            )
        session.commit()
        before = session.execute(
            text(
                "select id, path, album_artist, album, track_number, track_total, disc_number, "
                "disc_total, date, genre from inventory_records order by id"
            )
        ).all()

    cohorts = CollectionCohortService(session_factory).infer()

    with session_factory() as session:
        after = session.execute(
            text(
                "select id, path, album_artist, album, track_number, track_total, disc_number, "
                "disc_total, date, genre from inventory_records order by id"
            )
        ).all()
    assert len(cohorts) == 1
    assert cohorts[0].track_total is not None
    assert cohorts[0].track_total.value == 3
    assert [tuple(row) for row in after] == [tuple(row) for row in before]


def test_review_cohort_scope_queries_only_selected_ids_and_reports_exclusions(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    selected_ids: list[int] = []
    selected_paths: list[Path] = []
    with session_factory() as session:
        repository = InventoryRepository(session)
        for track in range(1, 4):
            path = tmp_path / f"selected-{track}.mp3"
            record = repository.upsert_discovered_file(
                path=path,
                size_bytes=100 + track,
                modified_time_ns=200 + track,
                status="ok",
            )
            selected_ids.append(record.id)
            selected_paths.append(path)
            if track < 3:
                repository.mark_inspected(
                    path=path,
                    status="ok",
                    error_message=None,
                    title=f"Selected {track}",
                    artist="Band",
                    album="Scoped Album",
                    album_artist="Band",
                    track_number=track,
                    track_total=None,
                    disc_number=1,
                    disc_total=1,
                    year=2026,
                    date="2026",
                    genre="Rock",
                    artwork_count=0,
                    duration_seconds=180.0,
                    bitrate=320000,
                    sample_rate=44100,
                    channels=2,
                )
        unselected = tmp_path / "unselected-03.mp3"
        repository.upsert_discovered_file(
            path=unselected,
            size_bytes=999,
            modified_time_ns=999,
            status="ok",
        )
        repository.mark_inspected(
            path=unselected,
            status="ok",
            error_message=None,
            title="Unselected 3",
            artist="Band",
            album="Scoped Album",
            album_artist="Band",
            track_number=3,
            track_total=None,
            disc_number=1,
            disc_total=1,
            year=2026,
            date="2026",
            genre="Rock",
            artwork_count=0,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()

    analysis = CollectionCohortService(session_factory).infer_scope(
        AlbumCohortScope(tuple(selected_ids))
    )

    assert analysis.eligible_inventory_record_ids == tuple(selected_ids[:2])
    assert analysis.excluded_inventory_record_ids == (selected_ids[2],)
    assert len(analysis.cohorts) == 1
    assert tuple(member.path for member in analysis.cohorts[0].members) == tuple(selected_paths[:2])
    assert analysis.cohorts[0].track_total is not None
    assert analysis.cohorts[0].track_total.value == 2
    assert unselected not in tuple(member.path for member in analysis.cohorts[0].members)


def test_review_cohort_scope_rejects_stale_inventory_identity(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with pytest.raises(ValueError, match="stale inventory records"):
        CollectionCohortService(session_factory).infer_scope(AlbumCohortScope((1, 2)))
