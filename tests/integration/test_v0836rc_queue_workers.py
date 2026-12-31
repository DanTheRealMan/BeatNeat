"""0.8.36 (part RC): the whole Review queue is read by ranges of the inventory id in worker
processes, and the items and their order are the one query's
(``IdentificationReviewRepository.list_full_queue``).

Forty tracks with proposals of many confidences (several equal), some approved, others with a
featured credit (the settings' credit policy) or a genre spelled two ways (the library's most
common spelling): the queue read here and read by two workers must be equal, item for item, for
the whole queue and for ``undecided_only``; a session holding an uncommitted write reads here.
"""

from __future__ import annotations

import pickle
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session
from tests.integration.test_review_repository import _candidate
from tests.unit.application.test_v0836ra_review_queue_paths import _item

from beatneat.application import parallel_work, review_spellings, worker_reads
from beatneat.application.credit_spelling import LibraryArtistSpellings
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    _queue_range,
    _queue_range_items,
)
from beatneat.db.settings_repository import UserSettingsRepository


def _track(session_factory: object, path: Path, index: int) -> None:
    with session_factory() as session:  # type: ignore[operator]
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=path, size_bytes=100 + index, modified_time_ns=1, status="pending"
        )
        inventory.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=f"Current {index}",
            artist="Current artist",
            album="Current compilation",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre="Hip Hop" if index % 3 else "Hip-Hop",
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()


@pytest.fixture(autouse=True)
def _no_worker_left_behind() -> Iterator[None]:
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)
    yield
    parallel_work.shutdown_worker_pool(wait_seconds=5.0)


def test_the_queue_read_in_workers_is_the_one_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        UserSettingsRepository(session).save(UserSettings(featured_artist_policy="primary_only"))
        session.commit()
    for index in range(40):
        path = tmp_path / f"{index:02d} song.mp3"
        _track(factory, path, index)
        proposal = replace(
            _candidate(),
            provider_recording_id=f"recording-{index}",
            title=f"Canonical {index}",
            artist="Canonical artist feat. Guest" if index % 4 == 0 else "Canonical artist",
            genre="hip-hop" if index % 2 else None,
            confidence_score=round(0.6 + (index % 7) * 0.05, 2),  # equal confidences
            release_confidence_score=0.5,
        )
        with factory() as session:
            review = IdentificationReviewRepository(session)
            stored = review.replace_candidates(path, (proposal,))[0]
            if index % 5 == 0:
                review.approve_candidate(path, stored.id)
            session.commit()

    for undecided_only in (False, True):
        with factory() as session:
            here = IdentificationReviewRepository(session).list_full_queue(
                undecided_only=undecided_only, processes=1
            )
        with monkeypatch.context() as patch:
            patch.setattr(worker_reads, "MINIMUM_ROWS", 0)
            with factory() as session:
                repository = IdentificationReviewRepository(session)
                there = repository.list_full_queue(undecided_only=undecided_only, processes=2)
        assert there == here
        assert len(here) >= 30
    assert parallel_work.SHARED_POOL.started > 0

    # An uncommitted write in the session: workers would not see it, so it is read here.
    with monkeypatch.context() as patch:
        patch.setattr(worker_reads, "MINIMUM_ROWS", 0)
        with factory() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=tmp_path / "new.mp3", size_bytes=1, modified_time_ns=1, status="pending"
            )
            assert worker_reads.session_database(session) is None
            session.rollback()


def test_worker_queue_counts_library_artist_spellings_once_in_the_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_reads, "MINIMUM_ROWS", 0)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for number in range(4):
        path = tmp_path / f"track-{number}.mp3"
        _track(factory, path, number)
        with factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(path, (_candidate(),))

    count = 0
    # 0.8.65: the whole count comes from the covering indexes, with read_session as its fallback.
    original = review_spellings._read_whole_credits

    def count_read(session: Session, *scope: Any) -> LibraryArtistSpellings:
        nonlocal count
        count += 1
        return original(session, *scope)

    monkeypatch.setattr(review_spellings, "_read_whole_credits", count_read)
    for _ in range(2):
        with factory() as session:
            assert len(IdentificationReviewRepository(session).list_full_queue(processes=2)) == 4
    assert count == 1

    with factory.begin() as session:
        track = session.get(InventoryRecordModel, 1)
        assert track is not None
        track.artist = "A new spelling"
    with factory() as session:
        repo = IdentificationReviewRepository(session)
        assert repo.list_full_queue(processes=2) == repo.list_full_queue(processes=1)
    assert count == 2


def test_queue_process_returns_rows_in_bounded_transfer_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    rows = [_item(tmp_path / f"track-{number}.mp3", number) for number in range(300)]
    rows[140] = replace(
        rows[140],
        proposed_album_artist="A credited ensemble",
        proposed_positions=(5, 12, 1, 2),
        filename_identity=("agrees", 1.0, 1.0),
        date_choices=("1967-01-02", "1967-02-01"),
        approval_origin="manual",
    )
    monkeypatch.setattr(IdentificationReviewRepository, "_list_queue", lambda *_a, **_kw: rows)
    with factory() as session:
        policy = IdentificationReviewRepository(session)._genres

    buffers = _queue_range((str(database), 1, 300, False, False, policy, None))

    assert all(isinstance(buffer, bytes) for buffer in buffers)
    chunks = [pickle.loads(buffer) for buffer in buffers]
    assert len(chunks) > 1 and max(map(len, chunks)) <= 128
    assert list(_queue_range_items(buffers)) == rows


@pytest.mark.parametrize("processes", [1, 2])
def test_queue_reread_reuses_equal_rows_without_discarding_new_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processes: int
) -> None:
    monkeypatch.setattr(worker_reads, "MINIMUM_ROWS", 0)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    for number in range(8):
        path = tmp_path / f"track-{number}.mp3"
        _track(factory, path, number)
        with factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                path, (replace(_candidate(), title=f"Proposed {number}"),)
            )

    with factory() as session:
        expected = IdentificationReviewRepository(session).list_full_queue(processes=1)
    old_rows = {item.inventory_record_id: item for item in expected}
    changed = expected[4]
    old_rows[changed.inventory_record_id] = replace(changed, proposed_title="Earlier proposal")
    with factory() as session:
        reread = IdentificationReviewRepository(session).list_full_queue(
            processes=processes, previous_by_record=old_rows
        )

    assert reread == expected
    assert all(
        (item is old_rows[item.inventory_record_id])
        == (item.inventory_record_id != changed.inventory_record_id)
        for item in reread
    )


def test_the_queue_read_excludes_fingerprint_payloads_and_dossiers() -> None:
    from sqlalchemy.dialects.sqlite import dialect

    from beatneat.db.review_repository import _queue_statement

    sql = str(
        _queue_statement(
            limit=50, offset=0, normalized_path=None, damaged_only=False, undecided_only=False
        ).compile(dialect=dialect())
    )

    assert "fingerprint_payload" not in sql
    assert "inventory_records.fingerprint," not in sql
    # why_json is read: the row's warnings come from it (measured: 37 microseconds per song).


def test_opening_page_reads_only_a_bounded_inventory_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    monkeypatch.setattr(worker_reads, "MINIMUM_ROWS", 1)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    inside = tmp_path / "Beginning.mp3"
    outside = tmp_path / "Later.mp3"
    _track(factory, inside, 0)
    _track(factory, outside, 1)
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).where(InventoryRecordModel.id == 2).values(id=10_000)
        )
        review = IdentificationReviewRepository(session)
        for path in (inside, outside):
            review.replace_candidates(path, (replace(_candidate(), title=path.stem),))
    with factory() as session:
        review = IdentificationReviewRepository(session)
        full = review.list_full_queue(processes=1)
        opening = review.list_opening_queue()

    assert {row.path for row in full} == {str(inside), str(outside)}
    assert opening == [row for row in full if row.path == str(inside)]
