"""Library Needs facts derived only from the current indexed inventory."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from beatneat.application.album_index import read_album_index
from beatneat.db import repositories
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter, LibraryBrowse
from beatneat.domain.pipeline import FingerprintState, MetadataState
from beatneat.domain.scope import ScanRoot


def test_similar_audio_counts_other_exact_current_scoped_tracks(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    root = tmp_path / "Music"
    scope = InventoryFilter(
        scope_roots=(ScanRoot(root, recursive=True),),
        scope_required=True,
        include_unavailable=False,
    )
    with factory() as session:
        repository = InventoryRepository(session)
        fingerprints = IdentificationWorkRepository(session)
        for folder, name, status, duration in (
            (root, "First.mp3", "ok", 180.0),
            (root, "Second.flac", "ok", 180.0),
            (root, "Different duration.mp3", "ok", 180.001),
            (root, "Rechecking.mp3", "ok", 180.0),
            (root, ".Hidden.mp3", "ok", 180.0),
            (root, "Unavailable.mp3", "unavailable", 180.0),
            (tmp_path / "Other", "Outside.mp3", "ok", 180.0),
        ):
            row = repository.upsert_discovered_file(
                path=folder / name, size_bytes=100, modified_time_ns=100, status=status
            )
            fingerprints.attach_fingerprint(
                inventory_record_id=row.id,
                fingerprint_payload="synthetic-shared-fingerprint",
                duration_seconds=duration,
                generated_at=datetime.now(UTC),
            )
        for algorithm, version in (("chromaprint", "1"), ("manual", "2")):
            for number in (1, 2):
                row = repository.upsert_discovered_file(
                    path=root / f"{algorithm} {number}.mp3",
                    size_bytes=100,
                    modified_time_ns=100,
                    status="ok",
                )
                fingerprints.attach_fingerprint(
                    inventory_record_id=row.id,
                    fingerprint_payload="synthetic-archived-fingerprint",
                    duration_seconds=180,
                    generated_at=datetime.now(UTC),
                    algorithm=algorithm,
                    algorithm_version=version,
                )
        rechecking = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.filename == "Rechecking.mp3")
        )
        assert rechecking is not None
        rechecking.fingerprint_state = FingerprintState.RUNNING.value
        repository.upsert_discovered_file(
            path=root / "Legacy.mp3", size_bytes=100, modified_time_ns=100, status="ok"
        )
        repository.mark_fingerprint_ready(
            root / "Legacy.mp3",
            fingerprint="synthetic-shared-fingerprint",
            duration_seconds=180.0,
        )
        session.commit()

        rows = repository.list_page(
            limit=25,
            offset=0,
            sort_column=18,
            descending=True,
            inventory_filter=scope,
            include_needs=True,
        )
        assert [row.filename for row in rows[:2]] == ["First.mp3", "Second.flac"]
        assert [(row.needs, row.similar_tracks) for row in rows[:2]] == [
            (("similar_audio",), 1),
            (("similar_audio",), 1),
        ]
        assert all(row.needs == () and row.similar_tracks == 0 for row in rows[2:])
        assert repository.track_view_counts(scope).needs_attention == 2
        selected = replace(scope, text="First", browse=LibraryBrowse(need="similar_audio"))
        total, matches = repository.count_and_page(
            limit=10, inventory_filter=selected, include_needs=True
        )
        assert total == 1
        assert [(row.filename, row.similar_tracks) for row in matches] == [("First.mp3", 1)]

        history = replace(scope, include_unavailable=True)
        rows = repository.list_page(
            limit=25, offset=0, inventory_filter=history, include_needs=True
        )
        assert {row.filename: row.similar_tracks for row in rows} == {
            ".Hidden.mp3": 0,
            "Different duration.mp3": 0,
            "First.mp3": 1,
            "Legacy.mp3": 0,
            "Rechecking.mp3": 0,
            "Second.flac": 1,
            "Unavailable.mp3": 0,
            "chromaprint 1.mp3": 0,
            "chromaprint 2.mp3": 0,
            "manual 1.mp3": 0,
            "manual 2.mp3": 0,
        }
        repository.upsert_discovered_file(
            path=root / "Second.flac", size_bytes=101, modified_time_ns=100, status="ok"
        )
        assert repository.count(inventory_filter=selected) == 0
        assert repository.track_view_counts(scope).needs_attention == 0


def test_incomplete_album_requires_consistent_current_single_disc_tags(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    root = tmp_path / "Music"
    scope = InventoryFilter(
        scope_roots=(ScanRoot(root, recursive=True),),
        scope_required=True,
        include_unavailable=False,
    )
    with factory() as session:
        repository = InventoryRepository(session)
        for folder, name, album, artist, position, total, disc, status in (
            (root, "First.mp3", "Missing", "Band A", 1, 3, None, "ok"),
            (root, "Copy.mp3", " missing ", "band a", 1, 3, 0, "ok"),
            (root, "Third.mp3", "Missing", "Band A", 3, 3, 1, "ok"),
            (root / "Separate album", "Other artist.mp3", "Missing", "Band B", 1, 1, 1, "ok"),
            (root, "Unavailable.mp3", "Missing", "Band A", 2, 3, 1, "unavailable"),
            (root, ".Hidden.mp3", "Missing", "Band A", 2, 3, 1, "ok"),
            (tmp_path / "Other", "Outside.mp3", "Missing", "Band A", 2, 3, 1, "ok"),
            (root, "Complete 1.mp3", "Complete", "Band A", 1, 2, 1, "ok"),
            (root, "Complete 2.mp3", "Complete", "Band A", 2, 2, 1, "ok"),
            (root, "Unknown 1.mp3", "Unknown", "Band A", 1, 3, 1, "ok"),
            (root, "Unknown 2.mp3", "Unknown", "Band A", 2, None, 1, "ok"),
            (root, "Conflict 1.mp3", "Conflict", "Band A", 1, 3, 1, "ok"),
            (root, "Conflict 2.mp3", "Conflict", "Band A", 2, 4, 1, "ok"),
            (root, "Two discs 1.mp3", "Two discs", "Band A", 1, 3, 1, "ok"),
            (root, "Two discs 2.mp3", "Two discs", "Band A", 2, 3, 2, "ok"),
            (root, "Bad slot 1.mp3", "Bad slot", "Band A", 1, 2, 1, "ok"),
            (root, "Bad slot 2.mp3", "Bad slot", "Band A", 3, 2, 1, "ok"),
        ):
            record = repository.upsert_discovered_file(
                path=folder / name, size_bytes=100, modified_time_ns=100, status=status
            )
            row = session.get(InventoryRecordModel, record.id)
            assert row is not None
            row.album = album
            row.artist = artist
            row.title = row.filename
            row.genre = "Jazz"
            row.artwork_count = 1
            row.metadata_state = MetadataState.READ.value
            row.track_number = position
            row.track_total = total
            row.disc_number = disc
        session.commit()

        selected = replace(scope, browse=LibraryBrowse(need="incomplete_album"))
        total, rows = repository.count_and_page(
            limit=25, inventory_filter=selected, include_needs=True
        )
        assert total == repository.track_view_counts(scope).needs_attention == 3
        assert [(row.filename, row.needs) for row in rows] == [
            ("Copy.mp3", ("incomplete_album",)),
            ("First.mp3", ("incomplete_album",)),
            ("Third.mp3", ("incomplete_album",)),
        ]
        assert repository.count(inventory_filter=replace(selected, text="Complete 1")) == 0
        for text, needs in (
            ("First", ("incomplete_album",)),
            ("Complete 1", ()),
            ("Unknown 1", ()),
        ):
            one = repository.list_page(
                limit=1, offset=0, inventory_filter=replace(scope, text=text), include_needs=True
            )
            assert [row.needs for row in one] == [needs]
        # An explicit file outside saved roots supplies the missing position.
        widened = replace(selected, scope_files=(tmp_path / "Other" / "Outside.mp3",))
        assert repository.count(inventory_filter=widened) == 0


def test_mixed_credits_in_one_album_folder_do_not_report_missing_tracks(
    tmp_path: Path,
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = InventoryRepository(session)
        for album, artists in (
            ("Compilation", ("First Band", "Second Band", "Third Band")),
            ("Guest Appearances", ("Solo Artist", "Solo Artist feat. Guest")),
        ):
            for position, artist in enumerate(artists, 1):
                path = tmp_path / album / f"{position}.mp3"
                record = repository.upsert_discovered_file(
                    path=path, size_bytes=100, modified_time_ns=100, status="ok"
                )
                row = session.get(InventoryRecordModel, record.id)
                assert row is not None
                row.album = album
                row.artist = artist
                row.title = row.filename
                row.genre = "Jazz"
                row.artwork_count = 1
                row.metadata_state = MetadataState.READ.value
                row.track_number = position
                row.track_total = len(artists)
        session.commit()

        scope = InventoryFilter(include_unavailable=False)
        selected = replace(scope, browse=LibraryBrowse(need="incomplete_album"))
        assert repository.count(inventory_filter=selected) == 0
        assert repository.track_view_counts(scope).needs_attention == 0
        rows = repository.list_page(limit=1, offset=0, inventory_filter=scope, include_needs=True)
        assert len(rows) == 1 and rows[0].needs == ()

    albums = read_album_index(factory).albums
    assert len(albums) == 5
    assert all(album.tagged_completeness is None for album in albums)


@pytest.mark.parametrize("first_page", [True, False])
def test_background_page_yields_during_record_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_page: bool
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = InventoryRepository(session)
        for number in range(110):
            repository.upsert_discovered_file(
                path=tmp_path / f"Track {number:03}.mp3",
                size_bytes=100,
                modified_time_ns=100,
                status="ok",
            )
        session.commit()

        projected = 0
        yields: list[int] = []
        original = repositories._inventory_record

        def record(model: InventoryRecordModel) -> repositories.InventoryRecord:
            nonlocal projected
            projected += 1
            return original(model)

        monkeypatch.setattr(repositories, "_inventory_record", record)
        read = repository.count_and_page if first_page else repository.list_page
        offset = {} if first_page else {"offset": 0}
        read(
            limit=110,
            include_needs=True,
            between_chunks=lambda: yields.append(projected),
            inventory_filter=InventoryFilter(text="Track"),
            **offset,
        )

        assert projected == 110
        assert yields == sorted(yields)
        assert yields[-1] == projected
        assert len({count for count in yields if 0 < count < projected}) >= 2
