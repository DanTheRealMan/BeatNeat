"""An unfinished write never keeps its song out of the Library, whatever was decided since."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from tests.integration.test_artwork_projection import _PNG, _prepared
from tests.integration.test_file_projection import _candidate, _setup

from beatneat.application.artwork_projection import ArtworkProjectionService
from beatneat.application.file_projection import FileProjectionError, FileProjectionService
from beatneat.application.mutation_plan import MutationAuthorization
from beatneat.application.recovery_availability import defer
from beatneat.application.scan_service import ScanService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import inspect_media
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import InventoryRecordModel
from beatneat.db.proposal_continuity import NOW_CHANGED, review_notice
from beatneat.db.recent_file_changes import pending_write_proofs
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.domain.scope import OperationScope, ScanRoot


def _write(tmp_path: Path, *, moved: bool):  # type: ignore[no-untyped-def]
    """A tag change that reached the file, and nothing else."""
    setup = _setup(tmp_path, moved=moved)
    original = setup.source.read_bytes()
    receipt = setup.executor.apply(
        manifest=setup.manifest,
        authorization=MutationAuthorization(
            setup.manifest.manifest_id, True, moved, setup.candidate_id
        ),
    )
    return setup, receipt, original


def _cover(tmp_path: Path):  # type: ignore[no-untyped-def]
    path, factory, store, executor, provenance, authorization = _prepared(tmp_path)
    receipt = executor.apply(
        source=path,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    return path, factory, store, receipt


def _scan(factory, folder: Path) -> None:  # type: ignore[no-untyped-def]
    ScanService(factory, inspector=inspect_media).scan(
        OperationScope(roots=(ScanRoot(folder.resolve()),))
    )


def _shown(factory, path: Path):  # type: ignore[no-untyped-def]
    """The title in the Library, once its record is the one of the file as it is now."""
    with factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    found = path.stat()
    assert row is not None and row.status == "ok"
    assert (row.size_bytes, row.modified_time_ns) == (found.st_size, found.st_mtime_ns)
    return row.title


def _decide(factory, path: Path, candidate: str, person: str) -> None:  # type: ignore[no-untyped-def]
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        review.withdraw_approval(path)
        if person == "rejects":
            review.keep_unresolved(path, candidate, reason="not this one")


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("person", ["takes it back", "rejects"])
@pytest.mark.parametrize("moved", [False, True])
def test_a_finished_write_reaches_the_library_after_its_approval_changed(
    tmp_path: Path, moved: bool, person: str, restart: bool
) -> None:
    setup, receipt, original = _write(tmp_path, moved=moved)
    factory = setup.session_factory
    _decide(factory, setup.source, setup.candidate_id, person)
    if restart:
        factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
        recover_media_transactions(factory, collect_failures=True)
    _scan(factory, tmp_path / "library")

    store = FileTransactionEventStore(factory)
    assert _shown(factory, receipt.target_path) == "Projected title"
    assert store.load_transaction(receipt.operation_id)[-1].event_type == "COMMITTED"
    assert store.list_incomplete() == ()

    # Its Undo stays, and the Library follows that too.
    undo = setup.executor.undo(receipt)
    FileProjectionService(session_factory=factory).project(undo.operation_id)
    assert setup.source.read_bytes() == original
    _scan(factory, tmp_path / "library")
    assert _shown(factory, setup.source) == "Original title"
    assert store.list_incomplete() == ()


@pytest.mark.parametrize("person", ["takes it back", "rejects"])
@pytest.mark.parametrize("moved", [False, True])
def test_the_later_decision_stays(tmp_path: Path, moved: bool, person: str) -> None:
    setup, receipt, _original = _write(tmp_path, moved=moved)
    factory = setup.session_factory
    _decide(factory, setup.source, setup.candidate_id, person)

    def facts(path: Path) -> tuple[object, ...]:
        with factory() as session:
            row = InventoryRepository(session).get_by_path(path)
            review = IdentificationReviewRepository(session)
            candidates = review.list_current_candidates(path, limit=10)
            assert row is not None
            dossier = review.get_dossier(setup.candidate_id)
            assert dossier is not None and dossier.candidate.inventory_record_id == row.id
            assert dossier.candidate.status == ("rejected" if person == "rejects" else "proposed")
            assert review.get_approved_decision(path, setup.candidate_id) is None
            return (
                row.id,
                row.review_state,
                row.candidate_count,
                row.unresolved_reason,
                [(item.id, item.status) for item in candidates],
                review.count_decision_history(),
            )

    before = facts(setup.source)
    _scan(factory, tmp_path / "library")
    assert _shown(factory, receipt.target_path) == "Projected title"
    assert facts(receipt.target_path) == before
    undo = setup.executor.undo(receipt)
    FileProjectionService(session_factory=factory).project(undo.operation_id)
    assert facts(setup.source) == before


@pytest.mark.parametrize("newer", ["the same", "own values", "another proposal"])
@pytest.mark.parametrize("moved", [False, True])
def test_a_newer_approval_is_neither_used_up_nor_lost(
    tmp_path: Path, moved: bool, newer: str
) -> None:
    """The person withdrew the approval and approved again before the Library caught up. The song
    holds what the first approval said. A second one with other values has to be asked again."""
    setup, receipt, _original = _write(tmp_path, moved=moved)
    factory = setup.session_factory
    _decide(factory, setup.source, setup.candidate_id, "takes it back")
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        chosen = setup.candidate_id
        values = {}
        if newer == "another proposal":
            other = replace(_candidate(), title="Another title", provider_recording_id="another")
            [record] = review.replace_candidates(setup.source, (other,))
            chosen = record.id
        if newer == "own values":
            values[chosen] = ReviewDecisionValues(
                "My own title", "Projected artist", None, None, None, None, None, None
            )
        target = ReviewDecisionTarget(setup.source, chosen)
        review.approve_candidates((target,), values_by_candidate=values)

    def shown(path: Path) -> tuple[object, ...]:
        with factory() as session:
            row = InventoryRepository(session).get_by_path(path)
            review = IdentificationReviewRepository(session)
            dossier = review.get_dossier(chosen)
            assert row is not None and dossier is not None
            assert dossier.candidate.inventory_record_id == row.id
            assert review.get_approved_decision(path, chosen) is None
            notice = review_notice(row.unresolved_reason)
            return row.review_state, row.candidate_count, notice, dossier.candidate.status

    _scan(factory, tmp_path / "library")
    assert _shown(factory, receipt.target_path) == "Projected title"
    if newer == "the same":
        assert shown(receipt.target_path) == ("not_ready", 0, None, "applied")
        return
    assert shown(receipt.target_path) == ("required", 1, NOW_CHANGED, "proposed")
    if moved:  # Undo in place gives the approval of these exact bytes back. A rename asks again.
        undo = setup.executor.undo(receipt)
        FileProjectionService(session_factory=factory).project(undo.operation_id)
        assert shown(setup.source) == ("required", 1, NOW_CHANGED, "proposed")


@pytest.mark.parametrize("newer", ["the same", "own values", "another proposal"])
def test_a_newer_approval_is_not_used_up(tmp_path: Path, newer: str) -> None:
    """The person withdrew the approval and approved again before the Library caught up. The song
    holds what the first approval said. A second one with other values has to be asked again."""
    setup, receipt, _original = _write(tmp_path, moved=False)
    factory = setup.session_factory
    _decide(factory, setup.source, setup.candidate_id, "takes it back")
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        chosen = setup.candidate_id
        values = {}
        if newer == "another proposal":
            other = replace(_candidate(), title="Another title", provider_recording_id="another")
            [record] = review.replace_candidates(setup.source, (other,))
            chosen = record.id
        if newer == "own values":
            values[chosen] = ReviewDecisionValues(
                "My own title", "Projected artist", None, None, None, None, None, None
            )
        target = ReviewDecisionTarget(setup.source, chosen)
        review.approve_candidates((target,), values_by_candidate=values)

    def shown(path: Path) -> tuple[object, ...]:
        with factory() as session:
            row = InventoryRepository(session).get_by_path(path)
            review = IdentificationReviewRepository(session)
            dossier = review.get_dossier(chosen)
            assert row is not None and dossier is not None
            assert dossier.candidate.inventory_record_id == row.id
            assert review.get_approved_decision(path, chosen) is None
            notice = review_notice(row.unresolved_reason)
            return row.review_state, row.candidate_count, notice, dossier.candidate.status

    _scan(factory, tmp_path / "library")
    assert _shown(factory, receipt.target_path) == "Projected title"
    if newer == "the same":
        assert shown(receipt.target_path) == ("not_ready", 0, None, "applied")
        return
    assert shown(receipt.target_path) == ("required", 1, NOW_CHANGED, "proposed")


@pytest.mark.parametrize("moved", [False, True])
def test_a_record_that_a_scan_already_made_stays_as_it_is(tmp_path: Path, moved: bool) -> None:
    setup, receipt, original = _write(tmp_path, moved=moved)
    factory = setup.session_factory
    _decide(factory, setup.source, setup.candidate_id, "takes it back")
    found = receipt.target_path.stat()
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=receipt.target_path,
            size_bytes=found.st_size,
            modified_time_ns=found.st_mtime_ns,
            status="ok",
        )
    FileProjectionService(session_factory=factory).project(receipt.operation_id)
    assert _shown(factory, receipt.target_path) == "Projected title"
    head = setup.store.load_transaction(receipt.operation_id)[-1]
    assert head.event_type == "COMMITTED"
    undo = setup.executor.undo(receipt)
    FileProjectionService(session_factory=factory).project(undo.operation_id)
    assert setup.source.read_bytes() == original
    assert _shown(factory, setup.source) == "Original title"


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("cover", [False, True])
def test_a_change_from_outside_is_read_and_closes_the_entry(
    tmp_path: Path, cover: bool, restart: bool
) -> None:
    if cover:
        path, factory, store, receipt = _cover(tmp_path)
        events, service = store.list_events, ArtworkProjectionService
        database = tmp_path / "projection.sqlite3"
    else:
        setup, receipt, _original = _write(tmp_path, moved=False)
        path, factory, store = setup.source, setup.session_factory, setup.store
        events, service = store.load_transaction, FileProjectionService
        database = tmp_path / "inventory.sqlite3"
    tags = ID3(path)
    tags.setall("TIT2", [TIT2(encoding=3, text=["Another program"])])
    tags.save(path)
    theirs = path.read_bytes()
    # The writer has to hear about it: its change isn't in the file any more.
    with pytest.raises(RuntimeError):
        service(session_factory=factory).project(receipt.operation_id)
    if restart:
        factory = create_session_factory(create_database(database))
        recover_media_transactions(factory, collect_failures=True)

    _scan(factory, path.parent)

    assert _shown(factory, path) == "Another program" and path.read_bytes() == theirs
    head = events(receipt.operation_id)[-1]
    assert head.event_type == "RECOVERY_REQUIRED"
    assert head.payload["recovery_resolution"] == "superseded"
    assert head.payload["superseded_by_current_inventory"] is True
    assert store.list_incomplete() == ()


def test_a_writer_that_comes_after_the_scan_still_hears_of_the_outside_change(
    tmp_path: Path,
) -> None:
    setup, receipt, _original = _write(tmp_path, moved=False)
    tags = ID3(setup.source)
    tags.setall("TIT2", [TIT2(encoding=3, text=["Another program"])])
    tags.save(setup.source)
    _scan(setup.session_factory, setup.source.parent)
    with pytest.raises(FileProjectionError, match="changed right after"):
        FileProjectionService(session_factory=setup.session_factory).project(receipt.operation_id)


@pytest.mark.parametrize("cover", [False, True])
def test_a_song_without_a_library_record_comes_in(tmp_path: Path, cover: bool) -> None:
    if cover:
        path, factory, store, receipt = _cover(tmp_path)
        title, events = "Preserved title", store.list_events
    else:
        setup, receipt, _original = _write(tmp_path, moved=False)
        path, factory, store = setup.source, setup.session_factory, setup.store
        title, events = "Projected title", store.load_transaction
    with factory.begin() as session:
        row = session.scalars(select(InventoryRecordModel)).one()
        row.path = str(tmp_path / "Gone.mp3")
        row.normalized_path = row.path.casefold()
    _scan(factory, path.parent)
    assert _shown(factory, path) == title
    assert events(receipt.operation_id)[-1].event_type == "COMMITTED"


@pytest.mark.parametrize("cover", [False, True])
@pytest.mark.parametrize("lasting", [False, True])
def test_only_a_passing_failure_lets_the_song_wait_for_the_next_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cover: bool, lasting: bool
) -> None:
    if cover:
        path, factory, _store, _receipt = _cover(tmp_path)
        service = ArtworkProjectionService
    else:
        setup, _receipt, _original = _write(tmp_path, moved=False)
        path, factory = setup.source, setup.session_factory
        service = FileProjectionService
    error: Exception = (
        ValueError("a damaged entry")
        if lasting
        else OperationalError("UPDATE", {}, Exception("database is locked"))
    )

    def refuse(self, event):  # type: ignore[no-untyped-def]
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(service, "_project_atomically", refuse)
        _scan(factory, path.parent)
    with factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    found = path.stat()
    current = (row.size_bytes, row.modified_time_ns) == (found.st_size, found.st_mtime_ns)
    assert current is lasting
    _scan(factory, path.parent)
    _shown(factory, path)


def _open(tmp_path: Path, step: str, *, age: timedelta = timedelta()):  # type: ignore[no-untyped-def]
    """A write that stopped at ``step``, with the new song in its place."""
    setup, receipt, _original = _write(tmp_path, moved=True)
    done = setup.store.load_transaction(receipt.operation_id)
    head = next(event for event in done if event.event_type == step)
    with setup.session_factory.begin() as session:
        for trigger in session.scalars(
            text(
                "SELECT name FROM sqlite_schema WHERE type='trigger' AND tbl_name IN "
                "('file_transaction_events', 'pending_file_recovery')"
            )
        ).all():
            session.execute(text(f'DROP TRIGGER "{trigger}"'))
        session.execute(
            text("DELETE FROM file_transaction_events WHERE sequence > :at"), {"at": head.sequence}
        )
        session.execute(
            text("UPDATE file_transaction_events SET occurred_at = :at WHERE sequence = :head"),
            {"at": datetime.now(UTC) - age, "head": head.sequence},
        )
        session.execute(
            text(
                "INSERT OR REPLACE INTO pending_file_recovery"
                "(family, operation_id, event_sequence, volume) VALUES ('file', :op, :head, '')"
            ),
            {"op": receipt.operation_id, "head": head.sequence},
        )
    return setup, receipt, head


@pytest.mark.parametrize(
    "step",
    ["PROMOTION_INTENT", "TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT", "FILESYSTEM_COMMITTED"],
)
def test_every_step_of_a_running_write_is_protected(tmp_path: Path, step: str) -> None:
    setup, _receipt, _head = _open(tmp_path, step)
    with setup.session_factory() as session:
        assert len(pending_write_proofs(session)) == 1


@pytest.mark.parametrize("reason", ["old", "waits", "refused"])
def test_a_write_that_no_longer_runs_protects_nothing(tmp_path: Path, reason: str) -> None:
    setup, receipt, head = _open(
        tmp_path, "PROMOTION_INTENT", age=timedelta(days=1 if reason == "old" else 0)
    )
    if reason == "waits":
        defer(
            setup.session_factory,
            "file",
            receipt.operation_id,
            head.sequence,
            [receipt.target_path],
        )
    with setup.session_factory() as session:
        refused = {receipt.operation_id} if reason == "refused" else set()
        assert pending_write_proofs(session, refused=refused) == {}
