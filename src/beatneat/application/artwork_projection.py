"""Restart-safe projection of verified artwork transactions into inventory state."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, field
from pathlib import Path

from beatneat.application.artwork_mutation import (
    ArtworkMutationError,
    FileIdentity,
    _identity,
    _identity_from_event,
    _same_content,
)
from beatneat.application.audio_integrity import (
    AUDIT_VERSION,
    UNREACHABLE_CODE,
    inspect_audio_integrity,
)
from beatneat.application.projection_lock import projection_lock, recover_projections
from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.media import inspect_media
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository


class ArtworkProjectionError(RuntimeError):
    """Raised when a durable artwork filesystem commit cannot be projected safely."""


@dataclass(frozen=True, slots=True)
class ArtworkProjectionResult:
    operation_id: str
    resumed: bool


@dataclass(frozen=True, slots=True)
class ArtworkProjectionRecoverySummary:
    examined: int = 0
    completed: int = 0
    failed: int = 0
    # What failed for good, so the scan reads these songs itself (``recover_projections``).
    refused: frozenset[str] = field(default=frozenset(), compare=False)


class ArtworkProjectionService:
    """Complete or resume inventory projection for one durable artwork commit."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        inspector: Callable[[Path], InspectionResult] = inspect_media,
    ) -> None:
        self._session_factory = session_factory
        self._event_store = ArtworkTransactionEventStore(session_factory)
        self._inspector = inspector

    def project(self, operation_id: str) -> ArtworkProjectionResult:
        with projection_lock(operation_id):
            return self._project_locked(operation_id)

    def _project_locked(self, operation_id: str) -> ArtworkProjectionResult:
        events = self._event_store.list_events(operation_id)
        if not events:
            raise ArtworkProjectionError("Unknown artwork projection operation.")
        latest = events[-1]
        resumed = latest.event_type != "FILESYSTEM_COMMITTED"
        if latest.event_type == "COMMITTED":
            return ArtworkProjectionResult(operation_id, resumed=True)
        if latest.event_type == "FILESYSTEM_COMMITTED":
            latest = self._event_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="PROJECTION_INTENT",
                payload=latest.payload,
            )
        if latest.event_type == "PROJECTION_INTENT":
            try:
                self._project_atomically(latest)
            except (ArtworkMutationError, OSError, RuntimeError, ValueError) as exc:
                raise ArtworkProjectionError(
                    "Artwork filesystem commit is durable, but inventory projection failed."
                ) from exc
            latest = self._event_store.list_events(operation_id)[-1]
        if (
            latest.event_type == "RECOVERY_REQUIRED"
            and latest.payload.get("recovery_resolution") == "superseded"
        ):
            return ArtworkProjectionResult(operation_id, resumed=True)
        if latest.event_type == "PROJECTION_UPDATED":
            self._event_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="COMMITTED",
                payload=latest.payload,
            )
            if latest.transaction_kind == "artwork_undo" and latest.parent_operation_id:
                from beatneat.application.review_tag_history import forget_undone

                forget_undone(self._session_factory, [latest.parent_operation_id])
            return ArtworkProjectionResult(operation_id, resumed=resumed)
        if latest.event_type == "COMMITTED":
            return ArtworkProjectionResult(operation_id, resumed=resumed)
        raise ArtworkProjectionError(
            f"Artwork transaction is not ready for projection: {latest.event_type}."
        )

    def recover_pending(
        self,
        *,
        limit: int = 100,
        includes: Callable[[object], bool] | None = None,
        cancelled: Callable[[], bool] | None = None,
        only: Collection[str] | None = None,
    ) -> ArtworkProjectionRecoverySummary:
        def eligible(event: ArtworkTransactionEvent) -> bool:
            key = "source_path"
            return includes is None or includes(event.payload.get(key))

        return ArtworkProjectionRecoverySummary(
            *recover_projections(
                lambda after: self._event_store.list_incomplete(limit=limit, after_sequence=after),
                eligible,
                self._project_locked,
                scanning=includes is not None,
                cancelled=cancelled,
                only=only,
                expected_errors=(ArtworkProjectionError,),
            )
        )

    def _project_atomically(self, event: ArtworkTransactionEvent) -> None:
        source_value = event.payload.get("source_path")
        if not isinstance(source_value, str) or not source_value:
            raise ArtworkProjectionError("Artwork event has no durable source path.")
        source = Path(source_value)
        expected = _identity_from_event(event.payload.get("after"))
        try:
            current = _identity(source)
        except (ArtworkMutationError, OSError):
            # A later completed rescan or rename can legitimately remove the exact old path.
            # Retire only when its parent is available, proving this is not a disconnected SMB
            # share. The append-only receipt and backup remain available in History.
            if source.parent.is_dir() and not source.exists():
                payload = dict(event.payload)
                payload["superseded_by_missing_source"] = True
                payload["recovery_resolution"] = "superseded"
                self._event_store.append(
                    operation_id=event.operation_id,
                    parent_operation_id=event.parent_operation_id,
                    transaction_kind=event.transaction_kind,
                    event_type="RECOVERY_REQUIRED",
                    payload=payload,
                )
                return
            raise
        # 0.7.39: compared by content (size and SHA-256), as Undo does. The promoted cover on an
        # SMB share can carry another file ID and time than the staged copy recorded as "after"
        # (projections stayed blocked on that alone).
        if not _same_content(current, expected):
            superseding_operation = self._superseding_operation(event, source, current)
            inventory_superseded = self._inventory_matches_current(source, current)
            if superseding_operation is not None or inventory_superseded:
                payload = dict(event.payload)
                if superseding_operation is not None:
                    payload["superseded_by_operation_id"] = superseding_operation
                else:
                    payload["superseded_by_current_inventory"] = True
                payload["recovery_resolution"] = "superseded"
                self._event_store.append(
                    operation_id=event.operation_id,
                    parent_operation_id=event.parent_operation_id,
                    transaction_kind=event.transaction_kind,
                    event_type="RECOVERY_REQUIRED",
                    payload=payload,
                )
                return
            raise ArtworkProjectionError(
                "Artwork projection source does not match the durable filesystem commit."
            )
        inspection = self._inspector(source)
        if inspection.status == "error":
            raise ArtworkProjectionError(inspection.error_message or "MP3 inspection failed.")

        with self._session_factory.begin() as session:
            inventory = InventoryRepository(session)
            inventory_path = source
            before = _identity_from_event(event.payload.get("before"))
            if inventory.get_by_path(source) is None:
                aliases = tuple(
                    candidate
                    for candidate in inventory.list_equivalent_path_candidates(
                        path=source,
                        previous_size_bytes=before.size_bytes,
                        previous_modified_time_ns=before.modified_time_ns,
                    )
                    if _same_file(source, candidate)
                )
                if len(aliases) != 1:
                    raise ArtworkProjectionError(
                        "Artwork source does not resolve to one known inventory path."
                    )
                inventory_path = aliases[0]
            projected = inventory.project_artwork_source_identity(
                path=inventory_path,
                size_bytes=current.size_bytes,
                modified_time_ns=current.modified_time_ns,
                status=inspection.status,
                previous=(before.size_bytes, before.modified_time_ns),
                inspection=inspection,
                hashes=None
                if event.payload.get("truncated_frame_trimmed") is True
                else (before.sha256, current.sha256),
            )
            trimmed = event.payload.get("truncated_frame_trimmed") is True
            if projected is not None:
                fields = inspection.to_record()
                if (
                    not trimmed
                    and projected.duration_seconds is not None
                    and not projected.recording_check_pending
                ):
                    # Picture bytes can change the container's estimated length. Keep the
                    # lengths used to check the approved recording through repeated edits.
                    fields["duration_seconds"] = projected.duration_seconds
                    fields["header_duration_seconds"] = projected.header_duration_seconds
                inventory.mark_inspected(path=inventory_path, **fields)
            if projected is not None and trimmed:
                record = inventory.get_by_path(inventory_path)
                if record is not None:
                    audit = inspect_audio_integrity(record, inspector=lambda _path: inspection)
                    if any(finding.code == UNREACHABLE_CODE for finding in audit.findings):
                        raise ArtworkProjectionError("The trimmed track is unavailable for audit.")
                    inventory.save_audio_integrity_if_current(
                        inventory_record_id=record.id,
                        expected_size_bytes=current.size_bytes,
                        expected_modified_time_ns=current.modified_time_ns,
                        state=audit.state,
                        summary=audit.summary,
                        findings_document=json.dumps(
                            [asdict(finding) for finding in audit.findings],
                            ensure_ascii=False,
                            separators=(",", ":"),
                            sort_keys=True,
                        ),
                        audit_version=AUDIT_VERSION,
                        checked_at=audit.checked_at,
                    )
                    IdentificationWorkRepository(session).rebind_runs_to_source_snapshot(
                        inventory_record_id=record.id,
                        previous_size_bytes=before.size_bytes,
                        previous_modified_time_ns=before.modified_time_ns,
                        size_bytes=current.size_bytes,
                        modified_time_ns=current.modified_time_ns,
                    )
            self._event_store.append_in_session(
                session,
                operation_id=event.operation_id,
                parent_operation_id=event.parent_operation_id,
                transaction_kind=event.transaction_kind,
                event_type="PROJECTION_UPDATED",
                payload=event.payload,
            )

    def _superseding_operation(
        self,
        event: ArtworkTransactionEvent,
        source: Path,
        current: FileIdentity,
    ) -> str | None:
        """Return a later terminal write that exactly explains the current bytes."""

        for candidate in self._event_store.list_commits_after(
            str(source), after_sequence=event.sequence
        ):
            try:
                after = _identity_from_event(candidate.payload.get("after"))
            except ArtworkMutationError:
                continue
            if _same_content(after, current):
                return candidate.operation_id
        return None

    def _inventory_matches_current(self, source: Path, current: FileIdentity) -> bool:
        """Prove a later scan already represents current bytes before retiring old projection."""

        with self._session_factory() as session:
            inventory = InventoryRepository(session)
            record = inventory.get_by_path(source)
            if record is None:
                aliases = tuple(
                    candidate
                    for candidate in inventory.list_equivalent_path_candidates(
                        path=source,
                        previous_size_bytes=current.size_bytes,
                        previous_modified_time_ns=current.modified_time_ns,
                    )
                    if _same_file(source, candidate)
                )
                if len(aliases) != 1:
                    return False
                record = inventory.get_by_path(aliases[0])
            return bool(
                record is not None
                and record.status != "unavailable"
                and record.size_bytes == current.size_bytes
                and record.modified_time_ns == current.modified_time_ns
            )


def _same_file(left: Path, right: Path) -> bool:
    try:
        return left.samefile(right)
    except OSError:
        return False
