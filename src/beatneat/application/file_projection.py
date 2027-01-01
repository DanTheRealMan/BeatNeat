"""Restart-safe projection of verified file transactions into inventory state."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _same_content,
    capture_source_identity,
    receipt_from_event,
)
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.playlist_audio_facts import inspect_with_playlist_tags
from beatneat.application.projection_lock import projection_lock, recover_projections
from beatneat.audio.id3_reader import InspectionResult
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import (
    MAXIMUM_PAYLOAD_CHARACTERS,
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.identification_carry import PRIOR_EVIDENCE, SETTLED_IDENTIFICATION_STATES
from beatneat.db.recovery_resolution_fields import is_closed
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository


class FileProjectionError(RuntimeError):
    """Raised when a verified filesystem commit cannot be projected safely."""


class _SongChanged(FileProjectionError):
    """The song no longer holds what the change wrote or put back."""

    def __init__(
        self, event: FileTransactionEvent, found: tuple[Path, PathIdentity] | None = None
    ) -> None:
        done = "written" if event.transaction_kind == "file_apply" else "put back"
        super().__init__(
            f"The file changed right after it was {done}, so the Library was not updated."
        )
        self.found = found


@dataclass(frozen=True, slots=True)
class FileProjectionRecoverySummary:
    examined: int = 0
    completed: int = 0
    failed: int = 0
    # What failed for good, so the scan reads these songs itself (``recover_projections``).
    refused: frozenset[str] = field(default=frozenset(), compare=False)


class FileProjectionService:
    """Complete or resume inventory projection for one durable filesystem commit."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        inspector: Callable[[Path], InspectionResult] = inspect_with_playlist_tags,
    ) -> None:
        self._session_factory = session_factory
        self._event_store = FileTransactionEventStore(session_factory)
        self._inspector = inspector

    def project(self, operation_id: str) -> None:
        """Record a finished write. Its writer hears of it when the song changed since."""
        with projection_lock(operation_id):
            return self._project_locked(operation_id)

    def settle(self, operation_id: str) -> None:
        """As ``project``, for a write that was interrupted. If something else has changed its
        song since and the Library already shows that, the entry is closed: there is nothing
        left to record, and nothing that an Undo could put back."""
        with projection_lock(operation_id):
            self._settle_locked(operation_id)

    def _settle_locked(self, operation_id: str) -> None:
        try:
            self._project_locked(operation_id)
        except _SongChanged as changed:
            if not self._close_changed(operation_id, changed):
                raise

    def _close_changed(self, operation_id: str, changed: _SongChanged) -> bool:
        from beatneat.application.bulk_undo_recovery import in_open_undo

        event = self._event_store.load_transaction(operation_id)[-1]
        if event.event_type == "RECOVERY_REQUIRED":
            return is_closed(event.payload)
        if changed.found is None or in_open_undo(event, self._event_store):
            return False  # its batch finishes it
        with self._session_factory.begin() as session:
            if not _follows(InventoryRepository(session), *changed.found):
                return False  # a scan reads the song first
            self._event_store.append_in_session(
                session,
                operation_id=event.operation_id,
                parent_operation_id=event.parent_operation_id,
                transaction_kind=event.transaction_kind,
                event_type="RECOVERY_REQUIRED",
                payload={
                    **event.payload,
                    "recovery_resolution": "superseded",
                    "superseded_by_current_inventory": True,
                },
            )
        return True

    def _project_locked(self, operation_id: str) -> None:
        events = self._event_store.load_transaction(operation_id)
        if not events:
            raise FileProjectionError("Unknown file transaction projection operation.")
        latest = events[-1]
        if latest.event_type == "COMMITTED":
            return
        if latest.event_type == "FILESYSTEM_COMMITTED":
            latest = self._event_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="PROJECTION_INTENT",
                payload=latest.payload,
            )
        if latest.event_type == "PROJECTION_INTENT":
            self._project_atomically(latest)
            latest = self._event_store.load_transaction(operation_id)[-1]
        if (
            latest.event_type == "RECOVERY_REQUIRED"
            and latest.payload.get("recovery_resolution") == "superseded"
        ):
            if latest.payload.get("superseded_by_current_inventory"):
                # A scan read the song and closed the entry before its writer came to this.
                raise _SongChanged(latest)
            return
        if latest.event_type == "PROJECTION_UPDATED":
            self._event_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="COMMITTED",
                payload=latest.payload,
            )
            return
        if latest.event_type != "COMMITTED":
            raise FileProjectionError(
                f"File transaction is not ready for projection: {latest.event_type}."
            )

    def recover_pending(
        self,
        *,
        limit: int = 100,
        includes: Callable[[object], bool] | None = None,
        cancelled: Callable[[], bool] | None = None,
        only: Collection[str] | None = None,
    ) -> FileProjectionRecoverySummary:
        from beatneat.application.bulk_undo_recovery import in_open_undo

        def eligible(event: FileTransactionEvent) -> bool:
            key = "target" if event.transaction_kind == "file_apply" else "source"
            return (includes is None or includes(event.payload.get(key))) and not in_open_undo(
                event, self._event_store
            )

        return FileProjectionRecoverySummary(
            *recover_projections(
                lambda after: self._event_store.list_incomplete(limit=limit, after_sequence=after),
                eligible,
                self._settle_locked,
                scanning=includes is not None,
                cancelled=cancelled,
                only=only,
                expected_errors=(
                    FileProjectionError,
                    MetadataMutationError,
                    OSError,
                    ValueError,
                ),
            )
        )

    def _project_atomically(self, event: FileTransactionEvent) -> None:
        if event.transaction_kind == "file_apply":
            # Projection only needs to prove the committed target bytes. A backup may have been
            # pruned after the filesystem commit; that removes Undo eligibility but must not leave
            # an otherwise verified target permanently absent from Inventory.
            receipt = receipt_from_event(event, verify_current_files=False)
            inspect_path = receipt.target_path
            source_path = receipt.source_path
            target_path = receipt.target_path
            expected_identity = receipt.after
            previous_identity = receipt.before
            before_write = None
        else:
            if event.parent_operation_id is None:
                raise FileProjectionError("Undo projection has no durable Apply parent.")
            parent_events = self._event_store.load_transaction(event.parent_operation_id)
            if not parent_events or parent_events[-1].event_type != "COMMITTED":
                raise FileProjectionError("Undo projection parent is not durably committed.")
            receipt = receipt_from_event(parent_events[-1], verify_current_files=False)
            inspect_path = receipt.source_path
            source_path = receipt.target_path
            target_path = receipt.source_path
            if not inspect_path.exists():
                from beatneat.application.bulk_undo_recovery import in_open_undo, restored_path

                if not in_open_undo(event, self._event_store):
                    raise FileProjectionError("The restored song is missing.")
                # A later inventory move already relocated this very record.
                inspect_path = restored_path(receipt, self._event_store)
                source_path = target_path = inspect_path
            expected_identity = receipt.before
            previous_identity = receipt.after
            before_write = parent_events[-1].payload.get(PRIOR_EVIDENCE)
        identity = capture_source_identity(inspect_path)
        if not _same_content(identity, expected_identity):
            raise _SongChanged(event, (inspect_path, identity))
        inspection = self._inspector(inspect_path)
        if inspection.status == "error":
            raise FileProjectionError(inspection.error_message or "MP3 inspection failed.")

        with self._session_factory.begin() as session:
            inventory = InventoryRepository(session)
            # 0.8.13 (part X): the identification the write keeps (db.identification_carry):
            # identified after the Apply of an approval, otherwise the state before the write.
            before = inventory.identification_of(
                source_path,
                previous=(previous_identity.size_bytes, previous_identity.modified_time_ns),
            )
            carried: tuple[str, datetime | None] | None = (
                before
                if before is not None and before[0] in SETTLED_IDENTIFICATION_STATES
                else None
            )
            payload = dict(event.payload)
            independent = event.transaction_kind == "file_undo"
            recorded = False
            if event.transaction_kind == "file_apply":
                payload = _with_evidence(
                    payload, inventory.sound_evidence(source_path), previous_identity
                )
                review = IdentificationReviewRepository(session)
                try:
                    if review.approval_replaced(receipt.manifest.decision_id):
                        raise ValueError("The proposal was approved again with other values.")
                    independent = not review.mark_decision_applied(
                        source_path,
                        decision_id=receipt.manifest.decision_id,
                    )
                    if not independent and before is not None:
                        carried = (
                            "identified",
                            before[1]
                            if before[0] == "identified" and before[1]
                            else datetime.now(UTC),
                        )
                except ValueError:
                    # 0.9.11: the approval was taken back or replaced after the write began. The
                    # song holds exactly what was written, so the Library follows it and the
                    # change keeps its Undo. No approval is used up: the later decision stays.
                    independent = True
                    recorded = _follows(inventory, target_path, identity)
            # The musical-tag staging verifier proves audio and unmanaged tags are preserved.
            # Carry the Review facts only when the journal matches their exact previous bytes.
            hashes = (previous_identity.sha256_hex, identity.sha256_hex)
            letter_run = receipt.manifest.managed_values.letter_run_id
            patch = receipt.manifest.managed_values.tag_patch
            if (
                event.transaction_kind == "file_apply"
                and before is not None
                and letter_run is None
                and not (patch and patch.release_fill)
            ):
                from beatneat.db.own_edits import note_edits

                note_edits(session, receipt.manifest.decision_id, inspection.to_record(), payload)
            kept_open = (
                recorded
                or (
                    independent
                    and source_path == target_path == receipt.source_path
                    and inventory.project_review_write(
                        path=source_path,
                        previous=(previous_identity.size_bytes, previous_identity.modified_time_ns),
                        size_bytes=identity.size_bytes,
                        modified_time_ns=identity.modified_time_ns,
                        inspection=inspection,
                        payload=payload,
                        undo=before_write,
                        hashes=hashes,
                    )
                )
            ) or (
                (letter_run is not None or (patch is not None and patch.release_fill))
                and source_path == target_path == receipt.source_path
                and inspection.status == "ok"
                and inventory.project_unchanged_audio(
                    path=source_path,
                    expected_run_id=letter_run,
                    hashes=hashes,
                    previous=(previous_identity.size_bytes, previous_identity.modified_time_ns),
                    size_bytes=identity.size_bytes,
                    modified_time_ns=identity.modified_time_ns,
                )
            )
            if not kept_open:
                try:
                    inventory.project_committed_file(
                        source_path=source_path,
                        target_path=target_path,
                        size_bytes=identity.size_bytes,
                        modified_time_ns=identity.modified_time_ns,
                        status=inspection.status,
                        verified_previous=(
                            previous_identity.size_bytes,
                            previous_identity.modified_time_ns,
                        ),
                        hashes=hashes,
                        keep_review=independent and source_path != target_path,
                    )
                except ValueError:
                    # The old record is gone, or a scan already made one with facts of its own.
                    if not _follows(inventory, target_path, identity):
                        raise
                    kept_open = True
            inventory.mark_inspected(
                keep_duration=before is not None,
                path=target_path,
                custom_tag_values=inspection.custom_tag_values
                if inspection.custom_tag_identity
                == (identity.size_bytes, identity.modified_time_ns)
                else None,
                **inspection.to_record(),
            )
            if carried is not None and not kept_open:
                inventory.carry_identification(
                    target_path, state=carried[0], identified_at=carried[1]
                )
            if event.transaction_kind == "file_undo":
                # 0.9.10: the bytes from before the write are back, proven above.
                inventory.project_restored_file(
                    path=target_path,
                    size_bytes=identity.size_bytes,
                    modified_time_ns=identity.modified_time_ns,
                    evidence=before_write,
                )
            self._event_store.append_in_session(
                session,
                operation_id=event.operation_id,
                parent_operation_id=event.parent_operation_id,
                transaction_kind=event.transaction_kind,
                event_type="PROJECTION_UPDATED",
                payload=payload,
            )


def _follows(inventory: InventoryRepository, path: Path, identity: PathIdentity) -> bool:
    """Whether the Library's record of ``path`` is the one of the file as it is now."""
    record = inventory.get_by_path(path)
    return (
        record is not None
        and record.status != "unavailable"
        and (record.size_bytes, record.modified_time_ns)
        == (identity.size_bytes, identity.modified_time_ns)
    )


def _with_evidence(
    payload: dict[str, object], known: dict[str, object], before: PathIdentity
) -> dict[str, object]:
    """The write's journal entry with what the Library knew of the song's sound before it. An
    entry that has no room for it stays as it is: the Undo then has the song measured again."""

    if known.get("current_fingerprint_id") is None and "audio_integrity_checked_at" not in known:
        return payload  # nothing was measured
    if (known.get("size_bytes"), known.get("modified_time_ns")) != (
        before.size_bytes,
        before.modified_time_ns,
    ):
        return payload
    candidate = {**payload, PRIOR_EVIDENCE: known}
    size = len(json.dumps(candidate, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
    return candidate if size <= MAXIMUM_PAYLOAD_CHARACTERS else payload
