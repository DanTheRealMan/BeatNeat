"""0.8.13 part X: marked covers follow the file's moves (``cover_marker_repository``).

The artwork journal names a file by its path at write time. A stand-in (representative) cover
counts at the file's current path, through the inventory path history: a rename chain, a
case-only rename, a move into an album folder. The newest committed, not undone, not superseded
rule holds per file, and a path another file takes later never inherits the earlier file's
marker. Schema from the ORM models (no journal guards), events and history inserted directly
with explicit times; no media.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.cover_marker_repository import marked_cover_commits
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import ArtworkTransactionEventModel, Base, InventoryRecordModel

_T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)
_REPRESENTATIVE = {"representative": True, "representative_kind": "keyword_image"}


def _at(minutes: int) -> datetime:
    return _T0 + timedelta(minutes=minutes)


@pytest.fixture
def factory(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'covers.sqlite3'}")
    Base.metadata.create_all(engine)
    inventory_path_history.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _record(session: Session, path: Path, *, status: str = "ok") -> int:
    model = InventoryRecordModel(
        path=str(path),
        normalized_path=normalize_path(path),
        filename=path.name,
        size_bytes=100,
        modified_time_ns=1,
        status=status,
        discovered_at=_T0,
        album="Album",
    )
    session.add(model)
    session.flush()
    return int(model.id)


def _move(session: Session, record_id: int, target: Path, when: datetime) -> None:
    """Move a record as the inventory does: remember the path it leaves (unless only its
    spelling changes on a case-insensitive file system)."""

    model = session.get(InventoryRecordModel, record_id)
    assert model is not None
    if model.normalized_path != normalize_path(target):
        session.execute(
            inventory_path_history.insert().values(
                inventory_record_id=record_id,
                normalized_path=model.normalized_path,
                path=model.path,
                reason="apply",
                operation_id=None,
                recorded_at=when,
            )
        )
    model.path = str(target)
    model.normalized_path = normalize_path(target)
    model.filename = target.name
    session.flush()


def _cover(
    session: Session, path: Path, when: datetime, *, marker: dict[str, Any] | None = None
) -> str:
    operation_id = uuid.uuid4().hex
    payload: dict[str, Any] = {
        "schema_version": 2,
        "source_path": str(path),
        "artwork_provenance": {
            "provider_key": "wikimedia",
            "expected_url": "https://upload.wikimedia.org/a.jpg",
            "payload_sha256": "ab" * 32,
        },
    }
    if marker is not None:
        payload["cover_marker"] = marker
    session.add(
        ArtworkTransactionEventModel(
            operation_id=operation_id,
            event_index=3,
            parent_operation_id=None,
            transaction_kind="artwork_apply",
            event_type="COMMITTED",
            payload_document=json.dumps(payload),
            occurred_at=when,
        )
    )
    session.flush()
    return operation_id


def _undo(session: Session, parent: str, when: datetime) -> None:
    session.add(
        ArtworkTransactionEventModel(
            operation_id=uuid.uuid4().hex,
            event_index=3,
            parent_operation_id=parent,
            transaction_kind="artwork_undo",
            event_type="COMMITTED",
            payload_document=json.dumps({"schema_version": 2}),
            occurred_at=when,
        )
    )
    session.flush()


def test_a_rename_chain_of_several_steps_counts_the_cover_where_the_file_is_now(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    music = tmp_path / "Music"
    first, second, third = music / "track01.mp3", music / "Act - Song.mp3", music / "A - S.mp3"
    final = music / "Act" / "Album" / "Act - Song.mp3"
    with factory.begin() as session:
        record = _record(session, first)
        operation = _cover(session, first, _at(1), marker=_REPRESENTATIVE)
        _move(session, record, second, _at(2))
        _move(session, record, third, _at(3))
        _move(session, record, final, _at(4))

    with factory() as session:
        (commit,) = marked_cover_commits(session)
        by_current = marked_cover_commits(session, paths=[str(final)])
        by_journal = marked_cover_commits(session, paths=[str(first)])

    assert commit.operation_id == operation
    assert commit.source_path == str(final)
    assert commit.journal_path == str(first)
    assert commit.inventory_record_id == record
    assert commit.followed is True
    assert [item.operation_id for item in by_current] == [operation]
    assert [item.operation_id for item in by_journal] == [operation]


def test_a_case_only_rename_keeps_the_cover_on_the_file(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    before = tmp_path / "Music" / "act - song.mp3"
    after = tmp_path / "Music" / "Act - Song.mp3"
    with factory.begin() as session:
        record = _record(session, before)
        operation = _cover(session, before, _at(1), marker=_REPRESENTATIVE)
        _move(session, record, after, _at(2))

    with factory() as session:
        (commit,) = marked_cover_commits(session)
        (by_current,) = marked_cover_commits(session, paths=[str(after)])

    assert commit.operation_id == by_current.operation_id == operation
    assert commit.source_path == str(after)
    assert commit.inventory_record_id == record


def test_a_move_into_an_album_folder_and_a_later_cover_there_supersedes_the_stand_in(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    loose = tmp_path / "Music" / "Act - Song.mp3"
    filed = tmp_path / "Music" / "Act" / "Album" / "Act - Song.mp3"
    with factory.begin() as session:
        record = _record(session, loose)
        _cover(session, loose, _at(1), marker=_REPRESENTATIVE)
        _move(session, record, filed, _at(2))
    with factory() as session:
        (still_marked,) = marked_cover_commits(session)
    with factory.begin() as session:
        _cover(session, filed, _at(3))  # an original cover written to the moved file

    with factory() as session:
        after_original = marked_cover_commits(session)

    assert still_marked.source_path == str(filed)
    assert after_original == ()


def test_an_undone_stand_in_is_no_longer_the_files_cover(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    first = tmp_path / "Music" / "track.mp3"
    renamed = tmp_path / "Music" / "Act - Song.mp3"
    with factory.begin() as session:
        record = _record(session, first)
        operation = _cover(session, first, _at(1), marker=_REPRESENTATIVE)
        _move(session, record, renamed, _at(2))
        _undo(session, operation, _at(3))

    with factory() as session:
        assert marked_cover_commits(session) == ()


def test_a_newer_stand_in_after_a_move_is_the_one_listed(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    first = tmp_path / "Music" / "track.mp3"
    renamed = tmp_path / "Music" / "Act - Song.mp3"
    with factory.begin() as session:
        record = _record(session, first)
        _cover(session, first, _at(1), marker=_REPRESENTATIVE)
        _move(session, record, renamed, _at(2))
        newer = _cover(session, renamed, _at(3), marker={"below_preferred_size": {"width": 200}})

    with factory() as session:
        (commit,) = marked_cover_commits(session)

    assert commit.operation_id == newer
    assert commit.followed is False
    assert commit.marker == {"below_preferred_size": {"width": 200}}


def test_a_path_a_different_file_takes_later_never_inherits_the_marker(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    shared = tmp_path / "Music" / "Act - Song.mp3"
    moved_on = tmp_path / "Music" / "Act" / "Album" / "Act - Song.mp3"
    elsewhere = tmp_path / "Music" / "Other - Song.mp3"
    with factory.begin() as session:
        first_file = _record(session, shared)
        second_file = _record(session, elsewhere)
        operation = _cover(session, shared, _at(1), marker=_REPRESENTATIVE)
        _move(session, first_file, moved_on, _at(2))
        _move(session, second_file, shared, _at(3))
        # The second file's own original cover, at the reused path: no effect on the first.
        _cover(session, shared, _at(4))

    with factory() as session:
        listed = marked_cover_commits(session)
        for_second = marked_cover_commits(session, paths=[str(shared)])
        for_first = marked_cover_commits(session, paths=[str(moved_on)])

    assert [(item.operation_id, item.inventory_record_id) for item in listed] == [
        (operation, first_file)
    ]
    assert listed[0].source_path == str(moved_on)
    assert for_second == ()
    assert [item.inventory_record_id for item in for_first] == [first_file]


def test_a_removed_files_marker_stays_listed_on_its_record(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    path = tmp_path / "Music" / "gone.mp3"
    with factory.begin() as session:
        record = _record(session, path, status="unavailable")
        _cover(session, path, _at(1), marker=_REPRESENTATIVE)

    with factory() as session:
        (commit,) = marked_cover_commits(session)

    assert commit.inventory_record_id == record and commit.source_path == str(path)


def test_a_journal_path_no_record_ever_held_is_listed_as_the_journal_names_it(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    path = tmp_path / "Music" / "never-scanned.mp3"
    with factory.begin() as session:
        _cover(session, path, _at(1), marker=_REPRESENTATIVE)

    with factory() as session:
        (commit,) = marked_cover_commits(session)
        (narrowed,) = marked_cover_commits(session, paths=[str(path)])

    assert commit.inventory_record_id is None and commit.source_path == str(path)
    assert narrowed.operation_id == commit.operation_id


def test_the_reads_stay_batched_however_many_files_moved(
    factory: sessionmaker[Session], tmp_path: Path
) -> None:
    def statements_for(count: int) -> int:
        engine = factory.kw["bind"]
        with factory.begin() as session:
            for index in range(count):
                first = tmp_path / f"batch{count}" / f"track{index:03}.mp3"
                record = _record(session, first)
                _cover(session, first, _at(1), marker=_REPRESENTATIVE)
                _move(session, record, first.with_name(f"Act - Song {index:03}.mp3"), _at(2))
                # Original covers of other files after the marked ones: never resolved one by one.
                other = tmp_path / f"batch{count}" / f"other{index:03}.mp3"
                _record(session, other)
                _cover(session, other, _at(3))
        seen: list[str] = []

        def count_statement(*args: Any) -> None:
            seen.append(str(args[2]))

        event.listen(engine, "before_cursor_execute", count_statement)
        try:
            with factory() as session:
                commits = marked_cover_commits(session, limit=2000)
        finally:
            event.remove(engine, "before_cursor_execute", count_statement)
        assert len(commits) >= count
        return len(seen)

    few = statements_for(3)
    many = statements_for(120)
    assert many == few  # one read per kind, whatever the number of files


def test_the_marker_list_keeps_its_signature_and_fields() -> None:
    import inspect

    from beatneat.db.cover_marker_repository import MarkedCoverCommit

    parameters = inspect.signature(marked_cover_commits).parameters
    assert list(parameters) == ["session", "paths", "limit"]
    assert [field for field in MarkedCoverCommit.__dataclass_fields__][:7] == [
        "operation_id",
        "source_path",
        "committed_at",
        "marker",
        "provider_key",
        "expected_url",
        "payload_sha256",
    ]
