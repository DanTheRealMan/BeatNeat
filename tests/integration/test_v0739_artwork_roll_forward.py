"""0.7.39: a recovery-required cover Apply whose exact bytes prove it is rolled forward.

Example (v0.6 era, a NAS share): four artwork Applies (Ambrosia "Biggest Part of Me", STYX
"Show Me The Way", Eric Clapton "River of Tears", Al Stewart "Year of the Cat") ended
INTENT_RECORDED -> PREPARED -> PROMOTION_INTENT -> RECOVERY_REQUIRED within half a second although
each file holds exactly the staged bytes and each backup exactly the original: the promoted file
on the share carried another file ID and time than the staged copy, and the executor compared the
whole identity. RECOVERY_REQUIRED was terminal for artwork events (no transition out, unlike file
events since migration 0037), so nothing could record the write, and two Mariah Carey projections
stayed blocked on the same identity comparison. Synthetic fixtures only.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from alembic import command
from alembic.config import Config
from mutagen.id3 import APIC, ID3, TIT2
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from tests.journal_lookups import ARTWORK_LOOKUP_COLUMNS, artwork_lookup_values

from beatneat.application import artwork_mutation as mutation_module
from beatneat.application import artwork_recovery as recovery_module
from beatneat.application.artwork_mutation import (
    ArtworkMutationAuthorization,
    ArtworkMutationExecutor,
    ArtworkProvenance,
)
from beatneat.application.artwork_projection import ArtworkProjectionService
from beatneat.application.artwork_recovery import (
    artwork_apply_write_is_complete,
    recover_artwork_transactions,
    roll_forward_artwork_apply,
)
from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.application.scan_service import ScanService
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.db.artwork_execution_repository import ArtworkExecutionSnapshotRepository
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEventStore,
    _recovery_recheck,
)
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.scope import OperationScope, ScanRoot

_PNG = b"\x89PNG\r\n\x1a\n" + b"verified-artwork"
_MARKER = "previous.event_type = 'RECOVERY_REQUIRED'"


@pytest.fixture(autouse=True)
def _portable_verified_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use native recovery where supported. Only simulate removal on other platforms."""
    from beatneat.application.filesystem_safety import removes_verified_files

    if removes_verified_files():
        return

    def remove_after_descriptor_verification(path: Path, verifier: Callable[[int], bool]) -> bool:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            if not verifier(descriptor):
                return False
            path.unlink()
            return True
        finally:
            os.close(descriptor)

    monkeypatch.setattr(
        recovery_module, "remove_verified_file_by_handle", remove_after_descriptor_verification
    )


# --- startup recovery --------------------------------------------------------------------------


def test_restart_rolls_the_incident_forward_projects_it_and_keeps_undo(tmp_path: Path) -> None:
    incident = _incident(tmp_path)
    original = incident.backup.read_bytes()
    written = incident.source.read_bytes()
    events_before = _events(incident.store, incident.operation_id)
    assert artwork_apply_write_is_complete(incident.store.list_events(incident.operation_id))

    summary = recover_media_transactions(incident.store._session_factory)

    assert summary.artwork_rolled_forward == 1
    assert summary.artwork_projections_completed == 1
    assert _events(incident.store, incident.operation_id) == [
        *events_before,
        "RECOVERY_CLEANUP_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]
    events = incident.store.list_events(incident.operation_id)
    promotion = next(event for event in events if event.event_type == "PROMOTION_INTENT")
    committed = next(event for event in events if event.event_type == "FILESYSTEM_COMMITTED")
    assert committed.payload == promotion.payload
    # No media was written: the file keeps the cover bytes, the backup the original.
    assert incident.source.read_bytes() == written
    assert incident.backup.read_bytes() == original
    with incident.store._session_factory() as session:
        record = InventoryRepository(session).get_by_path(incident.source)
    assert record is not None
    assert (record.size_bytes, record.modified_time_ns) == (
        incident.source.stat().st_size,
        incident.source.stat().st_mtime_ns,
    )
    # Idempotent, and the cover can be undone like any committed one.
    again = recover_artwork_transactions(incident.store)
    assert (again.examined, again.rolled_forward) == (0, 0)
    executor = ArtworkMutationExecutor(event_store=incident.store)
    executor.undo(incident.operation_id)
    assert incident.source.read_bytes() == original


def test_history_offers_and_performs_the_roll_forward_without_a_media_write(
    tmp_path: Path,
) -> None:
    incident = _incident(tmp_path)
    written = incident.source.read_bytes()
    service = _attention(incident.store)

    item = next(
        item for item in service.inspect().items if item.operation_id == incident.operation_id
    )

    assert item.category == "artwork"
    assert item.event_type == "RECOVERY_REQUIRED"
    assert item.stage == "Committed write not recorded"
    assert item.severity == "attention"
    assert item.resolution_options == ("reconcile_inventory", "open_in_review")

    result = service.reconcile_inventory(
        [incident.operation_id],
        project_file=lambda _operation: None,
        project_artwork=ArtworkProjectionService(
            session_factory=incident.store._session_factory
        ).project,
    )

    assert result.reconciled == 1, result.items
    assert "recorded as committed" in result.items[0].detail
    assert _events(incident.store, incident.operation_id)[-1] == "COMMITTED"
    assert incident.source.read_bytes() == written
    assert all(
        attention.operation_id != incident.operation_id for attention in service.inspect().items
    )


def test_a_leftover_staged_copy_of_the_written_bytes_is_removed(tmp_path: Path) -> None:
    incident = _incident(tmp_path)
    incident.staged.write_bytes(incident.source.read_bytes())

    rolled = roll_forward_artwork_apply(incident.store, incident.operation_id)

    assert rolled is not None
    assert rolled.staged_copy_outcome == "removed"
    assert not incident.staged.exists()
    assert _events(incident.store, incident.operation_id)[-1] == "FILESYSTEM_COMMITTED"


@pytest.mark.parametrize(
    "damage",
    [
        "source_other_bytes",
        "source_original",
        "source_missing",
        "backup_missing",
        "backup_changed",
        "staged_other_bytes",
    ],
)
def test_ambiguous_states_stay_recovery_required_without_new_events(
    tmp_path: Path, damage: str
) -> None:
    incident = _incident(tmp_path)
    original = incident.backup.read_bytes()
    if damage == "source_other_bytes":
        tags = ID3(incident.source)
        tags.add(TIT2(encoding=3, text=["Somebody Else's Edit"]))
        tags.save(incident.source)
    elif damage == "source_original":
        incident.source.write_bytes(original)
    elif damage == "source_missing":
        incident.source.unlink()
    elif damage == "backup_missing":
        incident.backup.unlink()
    elif damage == "backup_changed":
        incident.backup.write_bytes(original[:-1] + b"X")
    else:
        incident.staged.write_bytes(b"unknown staged bytes")
    events_before = _events(incident.store, incident.operation_id)

    assert not artwork_apply_write_is_complete(incident.store.list_events(incident.operation_id))
    summary = recover_artwork_transactions(incident.store)
    reconciled = _attention(incident.store).reconcile_inventory(
        [incident.operation_id],
        project_file=lambda _operation: None,
        project_artwork=lambda _operation: None,
    )

    assert summary.rolled_forward == 0
    assert reconciled.review_required == 1
    assert _events(incident.store, incident.operation_id) == events_before


def test_evidence_that_changes_under_the_durable_intent_closes_it_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    incident = _incident(tmp_path)
    real = recovery_module._artwork_write_is_complete
    calls: list[int] = []

    def changes_after_the_intent(event: Any) -> bool:
        calls.append(1)
        return real(event) if len(calls) == 1 else False

    monkeypatch.setattr(recovery_module, "_artwork_write_is_complete", changes_after_the_intent)

    assert roll_forward_artwork_apply(incident.store, incident.operation_id) is None
    assert _events(incident.store, incident.operation_id)[-2:] == [
        "RECOVERY_CLEANUP_INTENT",
        "RECOVERY_REQUIRED",
    ]
    # The head is recovery-required again, so a later recheck may still roll it forward.
    monkeypatch.setattr(recovery_module, "_artwork_write_is_complete", real)
    assert roll_forward_artwork_apply(incident.store, incident.operation_id) is not None


def test_a_rollback_head_is_never_rolled_forward_or_called_not_promoted(tmp_path: Path) -> None:
    """Garth Brooks "The Night Will Only Know": PROMOTION_INTENT -> ROLLBACK_INTENT, closed
    RECOVERY_REQUIRED; afterwards the file holds the original and the backup is gone."""

    incident = _incident(tmp_path, close=False)
    latest = incident.store.list_events(incident.operation_id)[-1]
    incident.store.append(
        operation_id=incident.operation_id,
        transaction_kind="artwork_apply",
        event_type="ROLLBACK_INTENT",
        payload=latest.payload,
    )
    # A rollback that restored the original: by content it is the before bytes, but only
    # ROLLED_BACK may follow a rollback intent, so startup recovery leaves it for History.
    incident.source.write_bytes(incident.backup.read_bytes())

    summary = recover_artwork_transactions(incident.store)

    assert (summary.examined, summary.recovery_required, summary.rolled_forward) == (1, 1, 0)
    assert _events(incident.store, incident.operation_id)[-2:] == [
        "ROLLBACK_INTENT",
        "RECOVERY_REQUIRED",
    ]
    # Even with the cover bytes back in place and the backup intact, a rollback checkpoint is
    # not a promotion: it is never rolled forward.
    incident.source.write_bytes(incident.written)
    assert not artwork_apply_write_is_complete(incident.store.list_events(incident.operation_id))
    assert roll_forward_artwork_apply(incident.store, incident.operation_id) is None


def test_superseded_rollback_and_pre_promotion_heads_are_never_rolled_forward(
    tmp_path: Path,
) -> None:
    store, source, executor, provenance, authorization = _executor(tmp_path)
    # A crash before promotion: the file and backup are the original, nothing was published.
    pending = _crash_at(store, executor, source, provenance, authorization, "PROMOTION_INTENT")
    _close(store, pending)
    assert roll_forward_artwork_apply(store, pending) is None
    assert _events(store, pending)[-1] == "RECOVERY_REQUIRED"

    # An append-only superseded resolution is final: neither Python nor SQLite reopens it.
    second = tmp_path / "second"
    store2, source2, executor2, provenance2, authorization2 = _executor(second)
    receipt = executor2.apply(
        source=source2,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=second / "backups",
        provenance=provenance2,
        authorization=authorization2,
    )
    latest = store2.append(
        operation_id=receipt.operation_id,
        transaction_kind="artwork_apply",
        event_type="PROJECTION_INTENT",
        payload=store2.list_events(receipt.operation_id)[-1].payload,
    )
    store2.append(
        operation_id=receipt.operation_id,
        transaction_kind="artwork_apply",
        event_type="RECOVERY_REQUIRED",
        payload={**latest.payload, "recovery_resolution": "superseded"},
    )
    assert roll_forward_artwork_apply(store2, receipt.operation_id) is None
    with pytest.raises(ValueError, match="terminal"):
        store2.append(
            operation_id=receipt.operation_id,
            transaction_kind="artwork_apply",
            event_type="RECOVERY_CLEANUP_INTENT",
            payload=latest.payload,
        )
    with pytest.raises(IntegrityError, match="invalid artwork transaction event transition"):
        _raw_append(store2, receipt.operation_id, "RECOVERY_CLEANUP_INTENT")
    assert recover_artwork_transactions(store2).rolled_forward == 0


def test_a_new_cover_whose_promoted_file_has_another_identity_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cause itself: verified by its bytes, the promoted cover commits normally."""

    store, source, executor, provenance, authorization = _executor(tmp_path)
    real_fsync = mutation_module._fsync_file
    original = source.read_bytes()

    def flush_then_retime(path: Path) -> None:
        real_fsync(path)
        if path == source and source.read_bytes() != original:
            stat = source.stat()
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 7_000_000_000))

    monkeypatch.setattr(mutation_module, "_fsync_file", flush_then_retime)

    receipt = executor.apply(
        source=source,
        artwork=EmbeddedArtwork(_PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )

    assert _events(store, receipt.operation_id)[-1] == "FILESYSTEM_COMMITTED"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == receipt.after.sha256
    assert source.stat().st_mtime_ns != receipt.after.modified_time_ns
    # The projection compares the bytes too.
    ArtworkProjectionService(session_factory=store._session_factory).project(receipt.operation_id)
    assert _events(store, receipt.operation_id)[-1] == "COMMITTED"


def test_the_repository_allows_only_the_one_recheck_transition() -> None:
    def head(kind: str, event_type: str, payload: dict[str, object]) -> Any:
        return SimpleNamespace(
            transaction_kind=kind, event_type=event_type, payload_document=json.dumps(payload)
        )

    required = head("artwork_apply", "RECOVERY_REQUIRED", {"source_path": "x"})
    assert _recovery_recheck(required, "artwork_apply", "RECOVERY_CLEANUP_INTENT")
    assert not _recovery_recheck(required, "artwork_apply", "FILESYSTEM_COMMITTED")
    assert not _recovery_recheck(required, "artwork_apply", "RECOVERY_REQUIRED")
    superseded = head("artwork_apply", "RECOVERY_REQUIRED", {"recovery_resolution": "superseded"})
    assert not _recovery_recheck(superseded, "artwork_apply", "RECOVERY_CLEANUP_INTENT")
    undo = head("artwork_undo", "RECOVERY_REQUIRED", {})
    assert not _recovery_recheck(undo, "artwork_undo", "RECOVERY_CLEANUP_INTENT")
    committed = head("artwork_apply", "COMMITTED", {})
    assert not _recovery_recheck(committed, "artwork_apply", "RECOVERY_CLEANUP_INTENT")


# --- the migration ----------------------------------------------------------------------------


@pytest.mark.migration_round_trip
def test_migration_0057_round_trip_and_the_database_guard(tmp_path: Path) -> None:
    incident = _incident(tmp_path)
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{incident.database}")
    assert _MARKER in _guard_sql(incident.store)

    command.downgrade(config, "0056_written_twin_lookup_indexes")
    assert _MARKER not in _guard_sql(incident.store)
    # The 0056 guard refuses the recheck; the rows already written are untouched.
    with pytest.raises(IntegrityError, match="invalid artwork transaction event transition"):
        _raw_append(incident.store, incident.operation_id, "RECOVERY_CLEANUP_INTENT")
    # Read with SQL: today's model also maps the columns 0091 adds.
    assert _raw_events(incident.store, incident.operation_id)[-1] == "RECOVERY_REQUIRED"

    command.upgrade(config, "head")
    assert _MARKER in _guard_sql(incident.store)
    # Once for a cover write, and since 0181 once for its Undo.
    assert _guard_sql(incident.store).count(_MARKER) == 2
    _raw_append(incident.store, incident.operation_id, "RECOVERY_CLEANUP_INTENT")
    assert _events(incident.store, incident.operation_id)[-1] == "RECOVERY_CLEANUP_INTENT"
    # An interrupted recheck is an incomplete head: startup recovery classifies it by content.
    summary = recover_artwork_transactions(incident.store)
    assert summary.recovered_committed == 1
    assert _events(incident.store, incident.operation_id)[-1] == "FILESYSTEM_COMMITTED"

    # The later recovery projection keeps this operation open until its inventory
    # update commits. Finish it before crossing the downgrade guard a second time.
    ArtworkProjectionService(session_factory=incident.store._session_factory).project(
        incident.operation_id
    )
    assert _events(incident.store, incident.operation_id)[-1] == "COMMITTED"
    command.downgrade(config, "0056_written_twin_lookup_indexes")
    command.upgrade(config, "head")
    assert _guard_sql(incident.store).count(_MARKER) == 2


# --- helpers ---------------------------------------------------------------------------------


class _Incident:
    def __init__(
        self,
        *,
        source: Path,
        store: ArtworkTransactionEventStore,
        operation_id: str,
        database: Path,
    ) -> None:
        self.source = source
        self.store = store
        self.operation_id = operation_id
        self.database = database
        payload = store.list_events(operation_id)[0].payload
        self.backup = Path(str(payload["backup_path"]))
        self.staged = Path(str(payload["staged_path"]))
        self.written = source.read_bytes()


def _incident(tmp_path: Path, *, close: bool = True) -> _Incident:
    """The production state: cover bytes in place under another time, original in the backup."""

    store, source, executor, provenance, authorization = _executor(tmp_path)
    original = source.read_bytes()
    real_fsync = mutation_module._fsync_file

    def stop_after_promotion(path: Path) -> None:
        if path == source and source.read_bytes() != original:
            raise SystemExit("simulated stop after promotion")
        real_fsync(path)

    mutation_module._fsync_file = stop_after_promotion  # type: ignore[assignment]
    try:
        with pytest.raises(SystemExit):
            executor.apply(
                source=source,
                artwork=EmbeddedArtwork(_PNG, "image/png"),
                backup_directory=tmp_path / "backups",
                provenance=provenance,
                authorization=authorization,
            )
    finally:
        mutation_module._fsync_file = real_fsync  # type: ignore[assignment]
    operation_id = store.list_recent(limit=1)[0].operation_id
    assert _events(store, operation_id)[-1] == "PROMOTION_INTENT"
    # The promoted file on the share: exactly the staged bytes under another time.
    stat = source.stat()
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    after = store.list_events(operation_id)[-1].payload["after"]
    assert isinstance(after, dict)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == after["sha256"]
    assert source.stat().st_mtime_ns != after["modified_time_ns"]
    # What the v0.6 executor recorded: the whole identity differed.
    if close:
        _close(store, operation_id)
    return _Incident(
        source=source,
        store=store,
        operation_id=operation_id,
        database=tmp_path / "events.sqlite3",
    )


def _close(store: ArtworkTransactionEventStore, operation_id: str) -> None:
    latest = store.list_events(operation_id)[-1]
    store.append(
        operation_id=operation_id,
        transaction_kind="artwork_apply",
        event_type="RECOVERY_REQUIRED",
        payload=latest.payload,
    )


def _crash_at(
    store: ArtworkTransactionEventStore,
    executor: ArtworkMutationExecutor,
    source: Path,
    provenance: ArtworkProvenance,
    authorization: ArtworkMutationAuthorization,
    event_type: str,
) -> str:
    real_append = store.append

    def crash(**kwargs: Any) -> object:
        if kwargs["event_type"] == event_type:
            raise SystemExit(f"simulated crash at {event_type}")
        return real_append(**kwargs)

    store.append = crash  # type: ignore[method-assign]
    try:
        with pytest.raises(SystemExit):
            executor.apply(
                source=source,
                artwork=EmbeddedArtwork(_PNG, "image/png"),
                backup_directory=source.parent.parent / "backups",
                provenance=provenance,
                authorization=authorization,
            )
    finally:
        store.append = real_append  # type: ignore[method-assign]
    return store.list_recent(limit=1)[0].operation_id


def _raw_append(store: ArtworkTransactionEventStore, operation_id: str, event_type: str) -> None:
    """Insert the next event with SQL only, so the database guard alone decides."""

    with store._session_factory.begin() as session:
        # 0.8.x (part Z, migration 0091): a payload may be stored compressed; it is copied as
        # its text either way (before 0091 the table has no compressed column).
        columns = {
            str(row[1])
            for row in session.execute(text("PRAGMA table_info(artwork_transaction_events)"))
        }
        document = journal_document_sql() if "payload_compressed" in columns else "payload_document"
        index, payload = session.execute(
            text(
                f"SELECT event_index, {document} FROM artwork_transaction_events "  # nosec B608
                "WHERE operation_id = :id ORDER BY event_index DESC LIMIT 1"
            ),
            {"id": operation_id},
        ).one()
        # 0.8.36 (part JX, migration 0096): an event carries its payload's lookup columns.
        lookups = (
            (f", {ARTWORK_LOOKUP_COLUMNS}", f", {artwork_lookup_values(':payload')}")
            if "review_decision_id" in columns
            else ("", "")
        )
        session.execute(
            text(
                "INSERT INTO artwork_transaction_events (operation_id, event_index, "  # nosec B608
                "parent_operation_id, transaction_kind, event_type, payload_document, "
                f"occurred_at{lookups[0]}) VALUES (:id, :index, NULL, 'artwork_apply', :type, "
                f":payload, :at{lookups[1]})"
            ),
            {
                "id": operation_id,
                "index": int(index) + 1,
                "type": event_type,
                "payload": payload,
                "at": datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" "),
            },
        )


def _guard_sql(store: ArtworkTransactionEventStore) -> str:
    with store._session_factory() as session:
        return str(
            session.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND "
                    "name = 'artwork_transaction_event_insert_guard'"
                )
            ).scalar_one()
        )


def _attention(store: ArtworkTransactionEventStore) -> RecoveryAttentionService:
    session_factory = store._session_factory
    return RecoveryAttentionService(
        file_store=FileTransactionEventStore(session_factory),
        artwork_store=store,
        bulk_store=BulkFileTransactionEventStore(session_factory),
    )


def _events(store: ArtworkTransactionEventStore, operation_id: str) -> list[str]:
    return [event.event_type for event in store.list_events(operation_id)]


def _raw_events(store: ArtworkTransactionEventStore, operation_id: str) -> list[str]:
    with store._session_factory() as session:
        return [
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT event_type FROM artwork_transaction_events WHERE operation_id = :id "
                    "ORDER BY event_index"
                ),
                {"id": operation_id},
            )
        ]


def _source_mp3(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Biggest Part of Me"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path.resolve()


def _executor(
    tmp_path: Path,
) -> tuple[
    ArtworkTransactionEventStore,
    Path,
    ArtworkMutationExecutor,
    ArtworkProvenance,
    ArtworkMutationAuthorization,
]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = _source_mp3(tmp_path / "music" / "Ambrosia - Biggest Part of Me.mp3")
    session_factory = create_session_factory(create_database(tmp_path / "events.sqlite3"))
    ScanService(session_factory, inspector=inspect_mp3, batch_size=1, progress_every=1).scan(
        OperationScope(roots=(ScanRoot(source.parent, recursive=True),))
    )
    event_store = ArtworkTransactionEventStore(session_factory)
    context_id = "review-candidate-1"
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-1",
        context_id=context_id,
        expected_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/a.jpg",
        payload_sha256=hashlib.sha256(_PNG).hexdigest(),
    )
    decision_id = str(uuid5(NAMESPACE_URL, f"review:{source}:{context_id}"))
    with session_factory.begin() as session:
        assert (
            session.scalar(select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id))
            is None
        )
        session.add(
            ReviewDecisionModel(
                id=decision_id,
                batch_id=str(uuid5(NAMESPACE_URL, f"batch:{source}:{context_id}")),
                inventory_record_id=1,
                candidate_id=context_id,
                path=str(source),
                decision="approved",
                reason=None,
                provider="test",
                provider_recording_id="recording-1",
                provider_release_id="release-1",
                proposed_title="Biggest Part of Me",
                proposed_artist="Ambrosia",
                proposed_album="One Eighty",
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
            )
        )
    authorization = ArtworkMutationAuthorization(decision_id, context_id, True)
    with session_factory.begin() as session:
        ArtworkExecutionSnapshotRepository(session).bind(
            source=source, provenance=provenance, authorization=authorization
        )
    return (
        event_store,
        source,
        ArtworkMutationExecutor(event_store=event_store),
        provenance,
        authorization,
    )
