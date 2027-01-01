"""0.8.4 part B: Home's facts: the library's size and the recent changes, one row per applied
batch, from the undoable journals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from beatneat.application.home_overview import read_home_overview, recent_changes
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.home_overview_repository import HomeOverviewRepository, JournalHead
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import ScanJobRepository
from beatneat.domain.scope import OperationScope, ScanRoot

NOW = datetime(2026, 11, 8, 15, 0, tzinfo=UTC)


def _id() -> str:
    return uuid4().hex


def _head(
    journal: str,
    kind: str,
    *,
    minutes_ago: float,
    sequence: int,
    operation_id: str | None = None,
    parent: str | None = None,
    source: str | None = None,
    target: str | None = None,
    members: int | None = None,
) -> JournalHead:
    return JournalHead(
        journal=journal,  # type: ignore[arg-type]
        sequence=sequence,
        operation_id=operation_id or _id(),
        parent_operation_id=parent,
        transaction_kind=kind,
        occurred_at=NOW - timedelta(minutes=minutes_ago),
        source=source,
        target=target,
        member_count=members,
    )


def test_single_writes_close_together_fold_into_one_batch_row() -> None:
    heads = [
        _head("file", "file_apply", minutes_ago=0, sequence=30, source="a.mp3", target="b/a.mp3"),
        _head("file", "file_apply", minutes_ago=4, sequence=20, source="c.mp3", target="c.mp3"),
        _head("file", "file_apply", minutes_ago=9, sequence=10, source="d.mp3", target="d.mp3"),
        # Over ten minutes before the next one: its own row.
        _head("file", "file_apply", minutes_ago=30, sequence=5, source="e.mp3", target="E.mp3"),
    ]

    rows = recent_changes(heads, {})

    assert [(row.category, row.count, row.moved) for row in rows] == [
        ("tags", 3, 1),
        ("tags", 1, 0),
    ]
    assert rows[0].operation_id is None  # three transactions: no single Undo
    assert rows[0].last_at - rows[0].first_at == timedelta(minutes=9)
    # A case-only rename is not a move; the one file's name and path are kept.
    assert rows[1].name == "E.mp3" and rows[1].path == "E.mp3"
    assert rows[1].operation_id == heads[3].operation_id


def test_a_batch_is_one_row_and_its_member_writes_are_not_repeated() -> None:
    batch = _id()
    members = [_id(), _id()]
    heads = [
        _head("bulk", "bulk_file_apply", minutes_ago=1, sequence=7, operation_id=batch, members=2),
        *(
            _head("file", "file_apply", minutes_ago=1.5, sequence=40 + index, operation_id=member)
            for index, member in enumerate(members)
        ),
        _head("bulk", "bulk_file_apply", minutes_ago=2, sequence=6, members=5),
    ]

    rows = recent_changes(heads, {batch: members})

    assert [(row.category, row.count) for row in rows] == [("batch", 2), ("batch", 5)]
    assert rows[0].operation_id == batch


def test_an_undo_is_its_own_row_and_marks_the_change_it_reversed() -> None:
    applied = _id()
    heads = [
        _head("file", "file_undo", minutes_ago=0, sequence=9, parent=applied, source="a.mp3"),
        _head("file", "file_apply", minutes_ago=30, sequence=5, operation_id=applied),
        _head("artwork", "artwork_apply", minutes_ago=40, sequence=3, source="x/cover.mp3"),
        _head("filename", "filename_apply", minutes_ago=50, sequence=2, members=4),
        _head("recovery", "duplicate_remove", minutes_ago=60, sequence=1, source="y/copy.mp3"),
    ]

    rows = recent_changes(heads, {})

    assert [(row.category, row.is_undo, row.undone) for row in rows] == [
        ("tags", True, False),
        ("tags", False, True),
        ("artwork", False, False),
        ("filename", False, False),
        ("duplicate_removal", False, False),
    ]
    assert rows[3].count == 4 and rows[3].name is None
    assert rows[2].name == "cover.mp3"
    assert rows[4].path == "y/copy.mp3"


def test_kinds_never_fold_into_each_other_and_the_limit_holds() -> None:
    heads = [
        _head("file", "file_apply", minutes_ago=index * 2, sequence=100 - index)
        if index % 2 == 0
        else _head("artwork", "artwork_apply", minutes_ago=index * 2, sequence=100 - index)
        for index in range(20)
    ]

    rows = recent_changes(heads, {}, limit=6)

    assert len(rows) == 6
    assert [row.category for row in rows] == ["tags", "artwork"] * 3


def _record(
    path: Path,
    *,
    artist: str | None,
    album_artist: str | None,
    album: str | None,
    status: str = "ok",
) -> InventoryRecordModel:
    return InventoryRecordModel(
        path=str(path),
        normalized_path=str(path).casefold(),
        filename=path.name,
        size_bytes=1,
        modified_time_ns=1,
        status=status,
        discovered_at=NOW,
        artist=artist,
        album_artist=album_artist,
        album=album,
    )


def test_the_library_status_counts_current_tracks_albums_and_artists(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        for name, artist, album_artist, album, status in (
            ("1.mp3", "Kate Bush", None, "Hounds of Love", "ok"),
            ("2.mp3", "kate bush ", None, "hounds of love", "ok"),  # the same album and artist
            ("3.mp3", "Kate Bush feat. Peter Gabriel", "Kate Bush", "The Dreaming", "ok"),
            ("4.mp3", "Neon Atlas", None, None, "ok"),  # an artist, no album
            ("5.mp3", None, None, None, "ok"),  # neither
            ("6.mp3", "Gone", None, "Gone Album", "unavailable"),  # not in the library
            (".hidden.mp3", "Hidden", None, "Hidden Album", "ok"),  # not in the library
        ):
            session.add(
                _record(
                    tmp_path / name,
                    artist=artist,
                    album_artist=album_artist,
                    album=album,
                    status=status,
                )
            )
    with factory() as session:
        jobs = ScanJobRepository(session)
        job = jobs.create_queued(OperationScope(roots=(ScanRoot(tmp_path),)))
        jobs.mark_running(job.id)
        jobs.finish(job.id, status="completed", now=NOW)
        session.commit()

    with factory() as session:
        status = HomeOverviewRepository(session).library_status()

    assert (status.tracks, status.albums, status.artists) == (5, 2, 2)
    assert status.last_scan_at == NOW
    assert not status.identified  # a new library: Home shows its first step

    for name, identified in (("6.mp3", False), ("4.mp3", True)):  # 6.mp3 is not in the library
        with factory.begin() as session:
            session.query(InventoryRecordModel).filter_by(filename=name).update(
                {"identification_state": "identified"}
            )
        with factory() as session:
            assert HomeOverviewRepository(session).library_status().identified is identified


def test_the_journal_heads_and_the_overview_read_the_removals(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = DuplicateRecoveryEventStore(factory)
    removed = _id()
    for operation_id, kind, path, details in (
        (removed, "duplicate_remove", tmp_path / "copy.mp3", None),
        (_id(), "duplicate_remove", tmp_path / "folder.jpg", {"artifact": "folder_art"}),
    ):
        store.append(
            operation_id=operation_id,
            transaction_kind=kind,  # type: ignore[arg-type]
            event_type="STARTED",
            source_path=path,
            message="Started",
            details=details,
            occurred_at=NOW,
        )
        store.append(
            operation_id=operation_id,
            transaction_kind=kind,  # type: ignore[arg-type]
            event_type="COMPLETED",
            source_path=path,
            message="Moved to recovery",
            details=details,
            occurred_at=NOW + timedelta(seconds=1),
        )

    with factory() as session:
        heads = HomeOverviewRepository(session).journal_heads(limit=10)
    kinds = sorted(head.transaction_kind for head in heads)
    assert kinds == ["duplicate_remove", "folder_art_remove"]
    assert {head.source for head in heads} == {
        str(tmp_path / "copy.mp3"),
        str(tmp_path / "folder.jpg"),
    }

    overview = read_home_overview(factory)
    assert overview.status.tracks == 0
    # 0.8.10: Home no longer reads the fingerprint look-alike count.
    assert not hasattr(overview, "duplicate_groups")
    assert {(row.category, row.count) for row in overview.changes} == {
        ("duplicate_removal", 1),
        ("folder_art", 1),
    }
    removal = next(row for row in overview.changes if row.category == "duplicate_removal")
    assert removal.operation_id == removed and removal.name == "copy.mp3"


@pytest.mark.parametrize("limit", [0, 1001, True])
def test_the_journal_read_is_bounded(tmp_path: Path, limit: object) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session, pytest.raises(ValueError, match="between 1 and 1000"):
        HomeOverviewRepository(session).journal_heads(limit=limit)  # type: ignore[arg-type]
