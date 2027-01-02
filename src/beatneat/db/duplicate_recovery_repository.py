"""Append-only activity events for recoverable duplicate-file operations.

0.7.43: readers find an operation by its id (``load_operation``), a completed removal by its source
path (``completed_for_source``) and a folder-art batch by its id (``completed_for_batch``), indexed
by migration 0060, instead of scanning a window of the newest events. Thousands of newer events (a
library-wide folder-art quarantine) therefore never hide an older Library Delete receipt from Undo
or the recovery check. Folder-art events (``details.artifact == "folder_art"``) carry their own
display kind and can be listed apart.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import func, literal_column, or_, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from beatneat.db.models import DuplicateRecoveryEventModel, RemovalPlaylistCheckpointModel

DuplicateRecoveryKind = Literal["duplicate_remove", "duplicate_restore", "library_delete"]
DuplicateRecoveryEventType = Literal["STARTED", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED"]

_FIRST_EVENTS = frozenset({"STARTED", "CANCELLED", "BLOCKED"})
_TERMINAL_EVENTS = frozenset({"COMPLETED", "FAILED"})
FOLDER_ART_ARTIFACT: Final = "folder_art"


def payload_path(path: str) -> Any:
    """``json_extract(payload_document, '<path>')`` with the path as a literal.

    A bound parameter would keep SQLite from matching the expression indexes of migration 0060.
    """

    if "'" in path:
        raise ValueError("A JSON path cannot contain a quote.")
    return func.json_extract(
        DuplicateRecoveryEventModel.payload_document, literal_column(f"'{path}'")
    )


@dataclass(frozen=True, slots=True)
class DuplicateRecoveryEvent:
    sequence: int
    operation_id: str
    event_index: int
    transaction_kind: DuplicateRecoveryKind
    event_type: DuplicateRecoveryEventType
    payload: dict[str, object]
    occurred_at: datetime
    # 0.7.43: "folder_artwork_quarantine" or "folder_artwork_restore" for folder-art events,
    # otherwise the transaction kind; History shows it ("Folder Artwork Quarantine").
    display_kind: str = ""


class DuplicateRecoveryEventStore:
    """Persist the latest visible state of every removal request, including refusals."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @property
    def session_factory(self) -> sessionmaker[Session]:
        return self._session_factory

    def prepare_playlists(self, event: DuplicateRecoveryEvent, proof: dict[str, object]) -> None:
        details = event.payload.get("details")
        if not isinstance(details, dict):
            raise ValueError("A playlist removal needs an exact durable intent.")
        plan = json.dumps(details.get("playlist_edits"), ensure_ascii=False, separators=(",", ":"))
        successor = details.get("playlist_successor")
        staged = json.dumps(proof, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        validate_removal_playlist_evidence(
            event.operation_id,
            event.transaction_kind,
            event.payload.get("source_path"),
            plan,
            None if successor is None else json.dumps(successor),
            staged,
        )
        with self._session_factory.begin() as session:
            session.add(
                RemovalPlaylistCheckpointModel(
                    operation_id=event.operation_id,
                    removal_event_sequence=event.sequence,
                    evidence_document=staged,
                )
            )

    def playlist_proof(self, operation_id: str) -> dict[str, object] | None:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            row = session.get(RemovalPlaylistCheckpointModel, operation_id)
            return None if row is None else _playlist_checkpoint_document(row.evidence_document)

    def pending_playlist_changes(self) -> tuple[DuplicateRecoveryEvent, ...]:
        model = DuplicateRecoveryEventModel
        later = aliased(model)
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(model)
                    .where(
                        model.event_type == "STARTED",
                        func.json_type(model.payload_document, "$.details.playlist_edits")
                        == "array",
                        ~select(later.sequence)
                        .where(later.operation_id == model.operation_id, later.event_index > 1)
                        .exists(),
                    )
                    .order_by(model.sequence)
                )
            )

    def playlist_changes(self) -> tuple[DuplicateRecoveryEvent, ...]:
        """0.9.10: every finished removal and restore that changed playlist files, the oldest
        first. Each one has its evidence row, so the rest of the journal is not read."""

        model = DuplicateRecoveryEventModel
        evidence = RemovalPlaylistCheckpointModel
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for row in session.scalars(
                    select(model)
                    .where(
                        model.operation_id.in_(select(evidence.operation_id)),
                        model.event_type == "COMPLETED",
                    )
                    .order_by(model.sequence)
                )
            )

    def append(
        self,
        *,
        operation_id: str,
        transaction_kind: DuplicateRecoveryKind,
        event_type: DuplicateRecoveryEventType,
        source_path: Path | str,
        message: str,
        details: dict[str, object] | None = None,
        occurred_at: datetime | None = None,
        fields_set: Iterable[str] | None = None,
        asked: Callable[[Session], None] | None = None,
    ) -> DuplicateRecoveryEvent:
        """``fields_set`` (0.8.64, bus 0122): the tag fields the operation set in the file it
        put back (``application/media_fields_set``), recorded on its terminal event; a
        managed restore sets none. ``asked`` (0.9.13) raises in this transaction when the change
        may not happen: then nothing is recorded."""

        _validate_operation_id(operation_id)
        payload: dict[str, object] = {
            "source_path": str(source_path) or "No file selected",
            "message": _bounded_message(message),
        }
        if details:
            payload["details"] = details
        if fields_set is not None:
            from beatneat.application.media_fields_set import FIELDS_SET_KEY
            from beatneat.application.media_fields_set import document as fields_document

            payload[FIELDS_SET_KEY] = fields_document(fields_set)
        document = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        with self._session_factory.begin() as session:
            previous = session.scalar(
                select(DuplicateRecoveryEventModel)
                .where(DuplicateRecoveryEventModel.operation_id == operation_id)
                .order_by(DuplicateRecoveryEventModel.event_index.desc())
                .limit(1)
            )
            if previous is None:
                if event_type not in _FIRST_EVENTS:
                    raise ValueError("Duplicate recovery activity must begin with a visible state.")
                event_index = 1
            else:
                if previous.event_type != "STARTED" or event_type not in _TERMINAL_EVENTS:
                    raise ValueError(
                        f"Illegal duplicate recovery transition: {previous.event_type!r} "
                        f"-> {event_type!r}."
                    )
                previous_payload = cast(dict[str, object], json.loads(previous.payload_document))
                if (
                    previous.transaction_kind != transaction_kind
                    or previous_payload.get("source_path") != payload["source_path"]
                ):
                    raise ValueError("Duplicate recovery operation identity cannot change.")
                event_index = previous.event_index + 1
            model = DuplicateRecoveryEventModel(
                operation_id=operation_id,
                event_index=event_index,
                transaction_kind=transaction_kind,
                event_type=event_type,
                payload_document=document,
                occurred_at=timestamp,
            )
            session.add(model)
            session.flush()
            if asked is not None:
                asked(session)
            return _event(model)

    def list_recent(
        self,
        *,
        limit: int = 100,
        artifact: Literal["any", "folder_art", "other"] = "any",
    ) -> tuple[DuplicateRecoveryEvent, ...]:
        """The newest events; ``artifact`` keeps only folder-art events or only the others."""

        if not 1 <= limit <= 1000:
            raise ValueError("Duplicate recovery event limit must be between 1 and 1000.")
        statement = select(DuplicateRecoveryEventModel)
        artifact_value = payload_path("$.details.artifact")
        if artifact == "folder_art":
            statement = statement.where(artifact_value == FOLDER_ART_ARTIFACT)
        elif artifact == "other":
            statement = statement.where(
                or_(artifact_value.is_(None), artifact_value != FOLDER_ART_ARTIFACT)
            )
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    statement.order_by(DuplicateRecoveryEventModel.sequence.desc()).limit(limit)
                )
            )
        return tuple(_event(model) for model in models)

    def load_operation(self, operation_id: str) -> tuple[DuplicateRecoveryEvent, ...]:
        """Every event of one operation in order, however many newer events exist (0.7.43)."""

        try:
            _validate_operation_id(operation_id)
        except ValueError:
            return ()
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(DuplicateRecoveryEventModel)
                    .where(DuplicateRecoveryEventModel.operation_id == operation_id)
                    .order_by(DuplicateRecoveryEventModel.event_index)
                )
            )
        return tuple(_event(model) for model in models)

    def latest_confirmed_folder_quarantine(self) -> DuplicateRecoveryEvent | None:
        """The newest successful folder quarantine requested directly, before any restore."""

        completed = DuplicateRecoveryEventModel
        started = aliased(DuplicateRecoveryEventModel)
        statement = (
            select(completed)
            .where(
                completed.transaction_kind == "library_delete",
                completed.event_type == "COMPLETED",
                payload_path("$.details.artifact") == FOLDER_ART_ARTIFACT,
                select(started.sequence)
                .where(
                    started.operation_id == completed.operation_id,
                    started.event_type == "STARTED",
                    func.json_extract(started.payload_document, "$.details.origin").is_(None),
                )
                .exists(),
            )
            .order_by(completed.sequence.desc())
            .limit(1)
        )
        with self._session_factory() as session:
            model = session.scalar(statement)
            return _event(model) if model is not None else None

    def interrupted_companions(self) -> tuple[DuplicateRecoveryEvent, ...]:
        """Return durable companion removal intents without a terminal result."""

        return self._interrupted_removals(payload_path("$.details.artifact") == "companion_file")

    def interrupted_managed_removals(self) -> tuple[DuplicateRecoveryEvent, ...]:
        """Return audio removal intents whose verified backup was bound before source removal."""

        return self._interrupted_removals(payload_path("$.details.managed_removal_intent") == 1)

    def interrupted_restores(self) -> tuple[DuplicateRecoveryEvent, ...]:
        """Restores that a stop left at their first entry. One that also changes playlists has a
        recovery of its own (``pending_playlist_changes``)."""

        return self._interrupted(
            ("duplicate_restore",),
            func.json_type(
                DuplicateRecoveryEventModel.payload_document, "$.details.playlist_edits"
            ).is_(None),
        )

    def _interrupted_removals(self, detail_condition: Any) -> tuple[DuplicateRecoveryEvent, ...]:
        return self._interrupted(("library_delete", "duplicate_remove"), detail_condition)

    def _interrupted(
        self, kinds: tuple[str, ...], detail_condition: Any
    ) -> tuple[DuplicateRecoveryEvent, ...]:
        model = DuplicateRecoveryEventModel
        later = aliased(DuplicateRecoveryEventModel)
        statement = select(model).where(
            model.transaction_kind.in_(kinds),
            model.event_type == "STARTED",
            detail_condition,
            ~select(later.sequence)
            .where(later.operation_id == model.operation_id, later.event_index > model.event_index)
            .exists(),
        )
        with self._session_factory() as session:
            return tuple(_event(row) for row in session.scalars(statement.order_by(model.sequence)))

    def completed_for_source(
        self, *, transaction_kind: DuplicateRecoveryKind, source_path: Path | str
    ) -> tuple[DuplicateRecoveryEvent, ...]:
        """Completed events of one kind for one source path, oldest first (0.7.43).

        The exact spelling is an indexed lookup (migration 0060). When it finds nothing, the source
        paths of that kind are compared with case and separators folded, reading only the path
        column, so another spelling of the same path is still found.
        """

        wanted = str(source_path)
        source_value = payload_path("$.source_path")
        base = (
            DuplicateRecoveryEventModel.transaction_kind == transaction_kind,
            DuplicateRecoveryEventModel.event_type == "COMPLETED",
        )
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(DuplicateRecoveryEventModel)
                    .where(*base, source_value == wanted)
                    .order_by(DuplicateRecoveryEventModel.sequence)
                )
            )
            if not models:
                key = _path_key(wanted)
                sequences = [
                    int(sequence)
                    for sequence, value in session.execute(
                        select(DuplicateRecoveryEventModel.sequence, source_value).where(*base)
                    )
                    if isinstance(value, str) and _path_key(value) == key
                ]
                if sequences:
                    models = tuple(
                        session.scalars(
                            select(DuplicateRecoveryEventModel)
                            .where(DuplicateRecoveryEventModel.sequence.in_(sequences))
                            .order_by(DuplicateRecoveryEventModel.sequence)
                        )
                    )
        return tuple(_event(model) for model in models)

    def restorable_library_removals(
        self, operation_ids: Iterable[str], *, include_duplicates: bool = False
    ) -> dict[str, str]:
        """Of these removals, the ones into managed recovery that no restore reversed
        yet: operation id -> the file's original path (0.8.37, part LE).

        Only the journal is read (two indexed lookups per chunk of 400); whether the recovery
        copy is still there and the original path still free is the restore preview's to
        check (``library.recovery.restore.preview``), as before any restore. A removal of an
        earlier session is offered for Undo from it, as the session's own removals were.
        """

        wanted = list(dict.fromkeys(value for value in operation_ids if value))
        found: dict[str, str] = {}
        model = DuplicateRecoveryEventModel
        kinds = (
            ("library_delete", "duplicate_remove") if include_duplicates else ("library_delete",)
        )
        with self._session_factory() as session:
            for start in range(0, len(wanted), 400):
                chunk = wanted[start : start + 400]
                removed = {
                    str(operation_id): path
                    for operation_id, path, destination, artifact, recovery_path in session.execute(
                        select(
                            model.operation_id,
                            payload_path("$.details.path"),
                            payload_path("$.details.destination"),
                            payload_path("$.details.artifact"),
                            payload_path("$.details.recovery_path"),
                        ).where(
                            model.operation_id.in_(chunk),
                            model.transaction_kind.in_(kinds),
                            model.event_type == "COMPLETED",
                        )
                    )
                    if (
                        destination == "managed_recovery"
                        or (artifact == "companion_file" and isinstance(recovery_path, str))
                    )
                    and isinstance(path, str)
                    and path
                }
                if not removed:
                    continue
                restored = {
                    str(value)
                    for (value,) in session.execute(
                        select(payload_path("$.details.parent_operation_id")).where(
                            model.transaction_kind == "duplicate_restore",
                            model.event_type == "COMPLETED",
                            payload_path("$.details.parent_operation_id").in_(list(removed)),
                        )
                    )
                    if value
                }
                found.update(
                    (operation, path)
                    for operation, path in removed.items()
                    if operation not in restored
                )
        return found

    def completed_for_batches(
        self, batch_operation_ids: Iterable[str]
    ) -> tuple[DuplicateRecoveryEvent, ...]:
        """The completed folder-image removals and restores of these batches (0.9.9, indexed)."""

        model = DuplicateRecoveryEventModel
        batches = list(dict.fromkeys(batch_operation_ids))
        with self._session_factory() as session:
            return tuple(
                _event(row)
                for start in range(0, len(batches), 400)
                for row in session.scalars(
                    select(model).where(
                        payload_path("$.details.batch_operation_id").in_(
                            batches[start : start + 400]
                        ),
                        model.event_type == "COMPLETED",
                    )
                )
            )

    def completed_for_batch(self, batch_operation_id: str) -> tuple[DuplicateRecoveryEvent, ...]:
        """Completed folder-art quarantine events of one batch, oldest first (0.7.43, indexed)."""

        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(DuplicateRecoveryEventModel)
                    .where(
                        payload_path("$.details.batch_operation_id") == batch_operation_id,
                        DuplicateRecoveryEventModel.transaction_kind == "library_delete",
                        DuplicateRecoveryEventModel.event_type == "COMPLETED",
                    )
                    .order_by(DuplicateRecoveryEventModel.sequence)
                )
            )
        return tuple(_event(model) for model in models)


def _path_key(value: str) -> str:
    return os.path.normcase(os.path.normpath(value.replace(chr(92), "/"))).casefold()


def validate_removal_playlist_evidence(
    operation_id: object,
    kind: object,
    source: object,
    edits: object,
    successor: object,
    proof: object,
) -> None:
    from beatneat.application.mutation_plan import _playlists_from_document
    from beatneat.application.playlist_file_transactions import playlist_swaps_from_evidence
    from beatneat.application.removal_playlists import PlaylistRemovalSuccessor

    if (
        not isinstance(operation_id, str)
        or not isinstance(source, str)
        or not isinstance(edits, str)
        or len(edits) > 131_072
        or kind not in {"duplicate_remove", "library_delete", "duplicate_restore"}
    ):
        raise ValueError("Playlist removal evidence requires an exact operation and source.")
    _validate_operation_id(operation_id)
    path = Path(source)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Playlist removal requires an absolute reviewed track path.")
    if successor is not None and (not isinstance(successor, str) or len(successor) > 16384):
        raise ValueError("Invalid retained playlist copy evidence.")
    target = (
        None
        if successor is None
        else PlaylistRemovalSuccessor.from_document(json.loads(successor)).path
    )
    if target == path:
        raise ValueError("The retained playlist copy is the removed track.")
    plan = _playlists_from_document(json.loads(edits))
    if not plan or any(
        not all(edit.matches_change(entry, path, target) for entry in edit.entries) for edit in plan
    ):
        raise ValueError("Playlist entries do not correspond to the exact removed track.")
    evidence = _playlist_checkpoint_document(proof)
    if kind == "duplicate_restore" and "undo" in evidence:
        # 0.9.10: other removals of these playlists still stand, or one was left as it is.
        from beatneat.application.removal_playlist_undo import undo_swaps

        undo_swaps(plan, path, evidence, operation_id=operation_id)
        return
    playlist_swaps_from_evidence(
        plan,
        evidence,
        undo=kind == "duplicate_restore",
        operation_id=operation_id,
    )


def _playlist_checkpoint_document(document: object) -> dict[str, object]:
    if not isinstance(document, str) or not 2 <= len(document) <= 262_144:
        raise ValueError("Playlist checkpoint evidence must be bounded JSON.")
    evidence = json.loads(document)
    if not isinstance(evidence, dict):
        raise ValueError("Playlist checkpoint evidence must be a JSON object.")
    return cast(dict[str, object], evidence)


def _validate_operation_id(operation_id: str) -> None:
    if len(operation_id) != 32 or any(
        character not in "0123456789abcdef" for character in operation_id
    ):
        raise ValueError(
            "Duplicate recovery operation ID must be 32 lowercase hexadecimal characters."
        )


def _bounded_message(message: str) -> str:
    cleaned = " ".join(message.split()).strip()
    if not cleaned:
        raise ValueError("Duplicate recovery activity message cannot be empty.")
    return cleaned[:4096]


def _event(model: DuplicateRecoveryEventModel) -> DuplicateRecoveryEvent:
    occurred_at = model.occurred_at
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=UTC)
    payload = cast(dict[str, object], json.loads(model.payload_document))
    return DuplicateRecoveryEvent(
        sequence=model.sequence,
        operation_id=model.operation_id,
        event_index=model.event_index,
        transaction_kind=cast(DuplicateRecoveryKind, model.transaction_kind),
        event_type=cast(DuplicateRecoveryEventType, model.event_type),
        payload=payload,
        occurred_at=occurred_at.astimezone(UTC),
        display_kind=_display_kind(model.transaction_kind, payload),
    )


def _display_kind(transaction_kind: str, payload: dict[str, object]) -> str:
    details = payload.get("details")
    if isinstance(details, dict) and details.get("artifact") == FOLDER_ART_ARTIFACT:
        return (
            "folder_artwork_restore"
            if transaction_kind == "duplicate_restore"
            else "folder_artwork_quarantine"
        )
    return transaction_kind
