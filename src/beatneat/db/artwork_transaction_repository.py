"""Append-only durable artwork transaction event store."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.home_overview_repository import HomeOverviewRepository
from beatneat.db.models import (
    ArtworkAuthorizationModel,
    ArtworkExecutionSnapshotModel,
    ArtworkTransactionEventModel,
    PendingFileRecoveryModel,
)
from beatneat.db.pending_file_recovery import attention_heads
from beatneat.domain.path_limits import bounded_operation_name, operation_name_candidates


def artwork_undo_staging_path(source: Path, operation_id: str) -> Path:
    """The copy a cover Undo stages beside the file (bounded since 0.7.60).

    ``.{name}.{operation id}.undo.stage`` whenever that is within the file-system limits,
    otherwise with the name shortened (``domain/path_limits.bounded_operation_name``).
    """

    return source.parent / bounded_operation_name(
        stem=source.name, token=operation_id, marker="undo.stage", parent=source.parent
    )


def artwork_undo_staging_paths(source: Path, operation_id: str) -> tuple[Path, ...]:
    """The bounded name, then the pre-0.7.60 one when it differs: what validation accepts."""

    return tuple(
        source.parent / name
        for name in operation_name_candidates(
            stem=source.name, token=operation_id, marker="undo.stage", parent=source.parent
        )
    )


TransactionKind = Literal["artwork_apply", "artwork_undo"]
EventType = Literal[
    "INTENT_RECORDED",
    "PREPARED",
    "PROMOTION_INTENT",
    "FILESYSTEM_COMMITTED",
    "PROJECTION_INTENT",
    "PROJECTION_UPDATED",
    "ROLLBACK_INTENT",
    "CLEANUP_INTENT",
    "RECOVERY_CLEANUP_INTENT",
    "COMMITTED",
    "ABORTED",
    "ROLLED_BACK",
    "RECOVERED_COMMITTED",
    "RECOVERED_NOT_PROMOTED",
    "RECOVERY_REQUIRED",
]

_TERMINAL_EVENTS = frozenset(
    {
        "COMMITTED",
        "ABORTED",
        "ROLLED_BACK",
        "RECOVERED_COMMITTED",
        "RECOVERED_NOT_PROMOTED",
        "RECOVERY_REQUIRED",
    }
)
_LEGAL_NEXT: dict[str, frozenset[str]] = {
    "INTENT_RECORDED": frozenset(
        {
            "PREPARED",
            "CLEANUP_INTENT",
            "RECOVERY_CLEANUP_INTENT",
            "RECOVERED_NOT_PROMOTED",
            "RECOVERY_REQUIRED",
        }
    ),
    "PREPARED": frozenset(
        {
            "PROMOTION_INTENT",
            "CLEANUP_INTENT",
            "RECOVERY_CLEANUP_INTENT",
            "RECOVERED_NOT_PROMOTED",
            "RECOVERY_REQUIRED",
        }
    ),
    "PROMOTION_INTENT": frozenset(
        {
            "FILESYSTEM_COMMITTED",
            "ROLLBACK_INTENT",
            "CLEANUP_INTENT",
            "RECOVERY_CLEANUP_INTENT",
            "RECOVERED_COMMITTED",
            "RECOVERED_NOT_PROMOTED",
            "RECOVERY_REQUIRED",
        }
    ),
    "FILESYSTEM_COMMITTED": frozenset({"PROJECTION_INTENT", "ROLLBACK_INTENT"}),
    "PROJECTION_INTENT": frozenset({"PROJECTION_UPDATED", "ROLLBACK_INTENT", "RECOVERY_REQUIRED"}),
    "PROJECTION_UPDATED": frozenset({"COMMITTED"}),
    "ROLLBACK_INTENT": frozenset({"ROLLED_BACK", "RECOVERY_REQUIRED"}),
    "CLEANUP_INTENT": frozenset({"ABORTED", "RECOVERED_NOT_PROMOTED", "RECOVERY_REQUIRED"}),
    "RECOVERY_CLEANUP_INTENT": frozenset(
        {"FILESYSTEM_COMMITTED", "RECOVERED_NOT_PROMOTED", "RECOVERY_REQUIRED"}
    ),
}

# An Undo that ended so failed before it changed the file: the Apply stands.
_UNCHANGED_BY_UNDO = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
# The cover writes that used a proposal's consents (``ix_artwork_authorization_candidate``, then
# ``uq_artwork_apply_review_decision_id``), and the Undos of one of them, oldest event first
# (``ix_artwork_event_undo_parent``). The kinds are literals: the two event indexes are partial.
_PROPOSAL_APPLIES_SQL = (
    "SELECT event.operation_id FROM artwork_authorizations AS consent "
    "INDEXED BY ix_artwork_authorization_candidate "
    "CROSS JOIN artwork_transaction_events AS event "
    "INDEXED BY uq_artwork_apply_review_decision_id ON event.review_decision_id = consent.id "
    "WHERE consent.candidate_id = :candidate AND event.transaction_kind = 'artwork_apply' "
    "AND event.event_index = 1 ORDER BY event.sequence DESC"
)
_APPLY_UNDOS_SQL = (
    "SELECT operation_id, event_type FROM artwork_transaction_events "
    "INDEXED BY ix_artwork_event_undo_parent "
    "WHERE transaction_kind = 'artwork_undo' AND parent_operation_id = :operation "
    "ORDER BY sequence"
)


@dataclass(frozen=True, slots=True)
class ArtworkTransactionEvent:
    """One validated immutable transaction event."""

    sequence: int
    operation_id: str
    event_index: int
    parent_operation_id: str | None
    transaction_kind: TransactionKind
    event_type: EventType
    payload: dict[str, object]
    occurred_at: datetime


class ArtworkTransactionEventStore:
    """Write legal artwork transaction transitions in short durable database transactions."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    @property
    def session_factory(self) -> SessionFactory:
        return self._session_factory

    def require_apply_authority(self, payload: dict[str, object]) -> None:
        """Fail unless payload names a matching immutable artwork-only authorization."""

        _validate_payload(payload)
        with self._session_factory() as session:
            _require_durable_review_authority(session, payload)

    def append(
        self,
        *,
        operation_id: str,
        transaction_kind: TransactionKind,
        event_type: EventType,
        payload: dict[str, object],
        occurred_at: datetime | None = None,
        parent_operation_id: str | None = None,
    ) -> ArtworkTransactionEvent:
        with self._session_factory.begin() as session:
            return self.append_in_session(
                session,
                operation_id=operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                payload=payload,
                occurred_at=occurred_at,
                parent_operation_id=parent_operation_id,
            )

    def append_in_session(
        self,
        session: Session,
        *,
        operation_id: str,
        transaction_kind: TransactionKind,
        event_type: EventType,
        payload: dict[str, object],
        occurred_at: datetime | None = None,
        parent_operation_id: str | None = None,
    ) -> ArtworkTransactionEvent:
        """Append inside a caller-owned transaction for atomic projection."""

        _validate_operation_id(operation_id)
        if parent_operation_id is not None:
            _validate_operation_id(parent_operation_id)
        if transaction_kind not in {"artwork_apply", "artwork_undo"}:
            raise ValueError("Artwork transaction kind is invalid.")
        if transaction_kind == "artwork_undo" and parent_operation_id is None:
            raise ValueError("Artwork undo transactions require a parent operation.")
        if transaction_kind == "artwork_apply" and parent_operation_id is not None:
            raise ValueError("Artwork apply transactions cannot have a parent operation.")
        timestamp = _as_utc(occurred_at or datetime.now(UTC))
        document = _encode_payload(payload)
        _validate_payload(payload)

        models = tuple(
            session.scalars(
                select(ArtworkTransactionEventModel)
                .where(ArtworkTransactionEventModel.operation_id == operation_id)
                .order_by(ArtworkTransactionEventModel.event_index)
            )
        )
        if not models:
            if event_type != "INTENT_RECORDED":
                raise ValueError("An artwork transaction must begin with INTENT_RECORDED.")
            if transaction_kind == "artwork_undo":
                parent_models = tuple(
                    session.scalars(
                        select(ArtworkTransactionEventModel)
                        .where(ArtworkTransactionEventModel.operation_id == parent_operation_id)
                        .order_by(ArtworkTransactionEventModel.event_index)
                    )
                )
                if (
                    not parent_models
                    or parent_models[-1].transaction_kind != "artwork_apply"
                    or parent_models[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
                ):
                    raise ValueError("Artwork undo requires a durable committed Apply parent.")
                claim_models = tuple(
                    session.scalars(
                        select(ArtworkTransactionEventModel)
                        .where(
                            ArtworkTransactionEventModel.transaction_kind == "artwork_undo",
                            ArtworkTransactionEventModel.parent_operation_id == parent_operation_id,
                        )
                        .order_by(ArtworkTransactionEventModel.sequence)
                    )
                )
                latest_claims: dict[str, ArtworkTransactionEventModel] = {}
                for claim in claim_models:
                    latest_claims[claim.operation_id] = claim
                if any(
                    claim.event_type not in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
                    for claim in latest_claims.values()
                ):
                    raise ValueError("Artwork Apply already has an active or completed Undo.")
                validate_artwork_undo_parent(
                    operation_id, document, parent_models[-1].payload_document
                )
            else:
                _require_durable_review_authority(session, payload)
            event_index = 1
        else:
            latest = models[-1]
            recheck = _recovery_recheck(
                latest, transaction_kind, event_type, history=models, document=document
            )
            if latest.event_type in _TERMINAL_EVENTS and not recheck:
                raise ValueError("Artwork transaction is already terminal.")
            if latest.transaction_kind != transaction_kind or (
                latest.parent_operation_id != parent_operation_id
            ):
                raise ValueError("Artwork transaction identity cannot change between events.")
            if not recheck and event_type not in _LEGAL_NEXT.get(latest.event_type, frozenset()):
                raise ValueError("Artwork event is not a legal transition from current state.")
            event_index = latest.event_index + 1
        model = ArtworkTransactionEventModel(
            operation_id=operation_id,
            event_index=event_index,
            parent_operation_id=parent_operation_id,
            transaction_kind=transaction_kind,
            event_type=event_type,
            payload_document=document,
            occurred_at=timestamp,
        )
        if model.event_index == 1:
            from beatneat.db.full_auto_runs import link_intent

            link_intent(session, operation_id, transaction_kind, model.occurred_at)
        session.add(model)
        session.flush()
        return _event(model)

    def list_events(self, operation_id: str) -> tuple[ArtworkTransactionEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            models = session.scalars(
                select(ArtworkTransactionEventModel)
                .where(ArtworkTransactionEventModel.operation_id == operation_id)
                .order_by(ArtworkTransactionEventModel.event_index)
            )
            return tuple(_event(model) for model in models)

    def committed_writes_from(self, size_bytes: int, sha256: str) -> tuple[Any, ...]:
        """Committed, not undone writes of any file that started from exactly these bytes.

        Metadata writes, cover writes and truncated-frame repairs, oldest first (0.7.55: the
        superseded rule for cover Applies; the file store offers the same query). Read-only.
        """

        from beatneat.db.written_twin_repository import WrittenTwinRepository

        with self._session_factory() as session:
            return WrittenTwinRepository(session).events_from(size_bytes, sha256)

    def standing_applies_of(self, candidate_id: str) -> tuple[ArtworkTransactionEvent, ...]:
        """The committed cover writes of the proposal ``candidate_id``, newest first. One whose
        Undo changed the file, or may have, is left out. Reads only that proposal's consents and
        their writes, each by its index (0.8.65)."""

        model = ArtworkTransactionEventModel
        standing: list[ArtworkTransactionEvent] = []
        with self._session_factory() as session:
            operations = session.execute(
                text(_PROPOSAL_APPLIES_SQL), {"candidate": candidate_id}
            ).scalars()
            for operation_id in operations.all():
                latest = session.scalars(
                    select(model)
                    .where(model.operation_id == operation_id)
                    .order_by(model.event_index.desc())
                    .limit(1)
                ).one()
                if latest.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                    continue
                undos = {
                    str(undo): str(event_type)
                    for undo, event_type in session.execute(
                        text(_APPLY_UNDOS_SQL), {"operation": operation_id}
                    )
                }
                if all(event_type in _UNCHANGED_BY_UNDO for event_type in undos.values()):
                    standing.append(_event(latest))
        return tuple(standing)

    def first_event_time(self, kind: str, operation_id: str) -> datetime | None:
        """When a metadata (``file``) or cover (``artwork``) operation recorded its intent."""

        from beatneat.db.models import FileTransactionEventModel

        model: Any = (
            FileTransactionEventModel if kind == "metadata" else ArtworkTransactionEventModel
        )
        with self._session_factory() as session:
            value = session.scalar(
                select(func.min(model.occurred_at)).where(model.operation_id == operation_id)
            )
        return None if value is None else _from_database_time(value)

    def undo_heads(self, parent_operation_id: str) -> tuple[str, ...]:
        """Read just the latest states of this Apply's Undos through the parent index."""

        _validate_operation_id(parent_operation_id)
        model = ArtworkTransactionEventModel
        latest: dict[str, str] = {}
        with self._session_factory() as session:
            for operation_id, event_type in session.execute(
                select(model.operation_id, model.event_type)
                .where(
                    model.transaction_kind == "artwork_undo",
                    model.parent_operation_id == parent_operation_id,
                )
                .order_by(model.sequence)
            ):
                latest[str(operation_id)] = str(event_type)
        return tuple(latest.values())

    def undo_committed(self, parent_operation_id: str) -> bool:
        return any(
            event in {"COMMITTED", "RECOVERED_COMMITTED"}
            for event in self.undo_heads(parent_operation_id)
        )

    def committed_apply(self, operation_id: str) -> ArtworkTransactionEvent | None:
        """Return the durable terminal Apply event for an exact operation identity."""

        events = self.list_events(operation_id)
        if not events:
            return None
        latest = events[-1]
        if latest.transaction_kind != "artwork_apply" or latest.event_type not in {
            "COMMITTED",
            "RECOVERED_COMMITTED",
        }:
            return None
        return latest

    def list_incomplete(
        self, *, limit: int | None = None, after_sequence: int = 0
    ) -> tuple[ArtworkTransactionEvent, ...]:
        """Return the latest nonterminal event for every interrupted operation.

        Since 0.7.15 the latest event per operation is chosen in SQL: loading every event of
        every operation (365,000 on the production history) took seconds at each startup.
        """

        opened = PendingFileRecoveryModel
        latest_sequences = select(opened.event_sequence).where(
            opened.family == "artwork", opened.volume == ""
        )
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(ArtworkTransactionEventModel)
                    .where(
                        ArtworkTransactionEventModel.sequence.in_(latest_sequences),
                        ArtworkTransactionEventModel.sequence > after_sequence,
                        ArtworkTransactionEventModel.event_type.not_in(_TERMINAL_EVENTS),
                    )
                    .order_by(ArtworkTransactionEventModel.sequence)
                    .limit(limit)
                )
            )
        return tuple(_event(model) for model in models)

    def list_attention(self, *, limit: int = 1000) -> tuple[ArtworkTransactionEvent, ...]:
        """Return each operation whose latest state still needs recovery or projection."""

        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Attention event limit must be between 1 and 1000.")
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(ArtworkTransactionEventModel).from_statement(
                        attention_heads(ArtworkTransactionEventModel)
                    ),
                    {"limit": limit},
                )
            )
        return tuple(_event(model) for model in models)

    def list_recent(
        self,
        *,
        limit: int = 100,
        sort_column: int = 1,
        descending: bool = True,
    ) -> tuple[ArtworkTransactionEvent, ...]:
        if limit < 1 or limit > 500:
            raise ValueError("Artwork transaction history limit must be between 1 and 500.")
        sort_expressions = (
            ArtworkTransactionEventModel.event_type,
            ArtworkTransactionEventModel.occurred_at,
            func.json_extract(ArtworkTransactionEventModel.payload_document, "$.source_path"),
            ArtworkTransactionEventModel.operation_id,
            ArtworkTransactionEventModel.parent_operation_id,
        )
        if isinstance(sort_column, bool) or not 0 <= sort_column < len(sort_expressions):
            raise ValueError("Artwork transaction sort column is invalid.")
        primary = sort_expressions[sort_column]
        ordered = primary.desc() if descending else primary.asc()
        with self._session_factory() as session:
            # 0.7.74: order the sequences first, then load only the chosen rows whole (as the
            # bulk store does); sorting whole rows read every event's payload.
            sequences = tuple(
                session.scalars(
                    select(ArtworkTransactionEventModel.sequence)
                    .order_by(ordered, ArtworkTransactionEventModel.sequence.desc())
                    .limit(limit)
                )
            )
            loaded = {
                model.sequence: model
                for model in session.scalars(
                    select(ArtworkTransactionEventModel).where(
                        ArtworkTransactionEventModel.sequence.in_(sequences)
                    )
                )
            }
            return tuple(_event(loaded[sequence]) for sequence in sequences if sequence in loaded)

    def list_commits_after(
        self, source_path: str, *, after_sequence: int, limit: int = 100
    ) -> tuple[ArtworkTransactionEvent, ...]:
        """Return the newest terminal commits of one exact source path after an event (0.7.15).

        Replaces a scan of the newest 500 events of every path: that missed older superseding
        commits and cost seconds per blocked projection on a large history.
        """

        with self._session_factory() as session:
            models = session.scalars(
                select(ArtworkTransactionEventModel)
                .where(
                    ArtworkTransactionEventModel.event_type.in_(
                        ("COMMITTED", "RECOVERED_COMMITTED")
                    ),
                    ArtworkTransactionEventModel.sequence > after_sequence,
                    func.json_extract(
                        ArtworkTransactionEventModel.payload_document, "$.source_path"
                    )
                    == source_path,
                )
                .order_by(ArtworkTransactionEventModel.sequence.desc())
                .limit(limit)
            )
            return tuple(_event(model) for model in models)

    def latest_undoable_apply(self) -> ArtworkTransactionEvent | None:
        """Return the newest committed Apply not consumed by a durable Undo.

        0.7.74: only the chosen event is loaded whole. 0.8.33: decided from the newest event
        back, stopping at the answer (``db/undo_eligibility``'s ``newest_undoable_sequence``);
        five columns of every event held the GIL from the window at each start.
        """

        model = ArtworkTransactionEventModel
        with self._session_factory() as session:
            sequence = HomeOverviewRepository(session).undoable_sequence("artwork")
            if sequence is None:
                return None
            chosen = session.get(model, sequence)
            return None if chosen is None else _event(chosen)


def _recovery_recheck(
    latest: ArtworkTransactionEventModel,
    transaction_kind: str,
    event_type: str,
    *,
    history: tuple[ArtworkTransactionEventModel, ...] = (),
    document: str | None = None,
) -> bool:
    """The recovery recheck transition for Apply (0057) and exact Undo evidence (0181)."""

    if (
        latest.event_type != "RECOVERY_REQUIRED"
        or event_type != "RECOVERY_CLEANUP_INTENT"
        or latest.transaction_kind != transaction_kind
    ):
        return False
    try:
        payload = json.loads(latest.payload_document)
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    if transaction_kind == "artwork_apply":
        return payload.get("recovery_resolution") != "superseded"
    checkpoint = next(
        (
            row
            for row in reversed(history)
            if row.event_type not in {"RECOVERY_REQUIRED", "RECOVERY_CLEANUP_INTENT"}
        ),
        None,
    )
    return (
        transaction_kind == "artwork_undo"
        and checkpoint is not None
        and checkpoint.event_type in {"INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"}
        and payload.get("recovery_resolution") is None
        and document == latest.payload_document == checkpoint.payload_document
    )


def _event(model: ArtworkTransactionEventModel) -> ArtworkTransactionEvent:
    payload = json.loads(model.payload_document)
    if not isinstance(payload, dict):  # pragma: no cover - repository writes only objects
        raise RuntimeError("Artwork transaction payload is not an object.")
    return ArtworkTransactionEvent(
        sequence=model.sequence,
        operation_id=model.operation_id,
        event_index=model.event_index,
        parent_operation_id=model.parent_operation_id,
        transaction_kind=cast(TransactionKind, model.transaction_kind),
        event_type=cast(EventType, model.event_type),
        payload=cast(dict[str, object], payload),
        occurred_at=_from_database_time(model.occurred_at),
    )


def _encode_payload(payload: object) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Artwork transaction payload must be a JSON object.")
    try:
        document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except (TypeError, ValueError) as exc:
        raise ValueError("Artwork transaction payload must contain only JSON values.") from exc
    if len(document) < 2 or len(document) > 65_536 or "\x00" in document:
        raise ValueError("Artwork transaction payload must be bounded and NUL-free.")
    return document


def _validate_payload(payload: object) -> None:
    from beatneat.providers.artwork_policy import provider_artwork_url_permitted

    if not isinstance(payload, dict):
        raise ValueError("Artwork transaction payload must be a JSON object.")
    if payload.get("schema_version") != 2:
        raise ValueError("Artwork transaction payload schema is unsupported.")
    for key in (
        "source_path",
        "backup_path",
        "staged_path",
        "review_decision_id",
        "review_candidate_id",
    ):
        value = payload.get(key)
        if not isinstance(value, str) or not value or len(value) > 32_768 or "\x00" in value:
            raise ValueError(f"Artwork transaction {key} is invalid.")
    if payload.get("apply_authorized") is not True:
        raise ValueError("Artwork transaction lacks explicit Apply authorization.")
    provenance = payload.get("artwork_provenance")
    if not isinstance(provenance, dict):
        raise ValueError("Artwork transaction lacks exact provider provenance.")
    if provenance.get("context_id") != payload.get("review_candidate_id"):
        raise ValueError("Artwork provenance is not bound to the approved Review candidate.")
    provider_key = provenance.get("provider_key")
    expected_url = provenance.get("expected_url")
    final_url = provenance.get("final_url")
    if (
        not isinstance(provider_key, str)
        or not isinstance(expected_url, str)
        or not isinstance(final_url, str)
    ):
        raise ValueError("Artwork provenance provider URLs are invalid.")
    if not all(
        provider_artwork_url_permitted(provider_key, value) for value in (expected_url, final_url)
    ):
        raise ValueError("Artwork provenance violated the provider URL policy.")
    digest = provenance.get("payload_sha256")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        raise ValueError("Artwork provenance payload digest is invalid.")


def _require_durable_review_authority(session, payload: dict[str, object]) -> None:  # type: ignore[no-untyped-def]
    from beatneat.db.artwork_execution_repository import artwork_snapshot_matches_event

    decision = session.scalar(
        select(ArtworkAuthorizationModel).where(
            ArtworkAuthorizationModel.id == payload["review_decision_id"]
        )
    )
    if (
        decision is None
        or decision.candidate_id != payload["review_candidate_id"]
        or decision.source_path != payload["source_path"]
    ):
        raise ValueError("Artwork Apply lacks matching durable artwork-only authorization.")
    snapshot = session.get(ArtworkExecutionSnapshotModel, payload["review_decision_id"])
    event_document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if snapshot is None or not artwork_snapshot_matches_event(
        snapshot.snapshot_document, event_document
    ):
        raise ValueError("Artwork Apply lacks the exact immutable artwork execution snapshot.")


def validate_artwork_undo_parent(
    operation_id: object, document: object, parent_document: object
) -> None:
    """Require an initial artwork Undo payload to derive from its Apply parent."""

    _validate_operation_id(operation_id)
    if not isinstance(document, str) or not isinstance(parent_document, str):
        raise ValueError("Artwork Undo parent payload is invalid.")
    payload = json.loads(document)
    parent = json.loads(parent_document)
    if not isinstance(payload, dict) or not isinstance(parent, dict):
        raise ValueError("Artwork Undo parent payload is invalid.")
    for key in (
        "source_path",
        "review_decision_id",
        "review_candidate_id",
        "apply_authorized",
        "artwork_provenance",
    ):
        if payload.get(key) != parent.get(key):
            raise ValueError("Artwork Undo authority does not match its durable Apply parent.")
    if payload.get("before") != parent.get("after"):
        raise ValueError("Artwork Undo source identity does not match its durable Apply parent.")
    if payload.get("after") is not None:
        raise ValueError("Artwork Undo intent cannot forge a restored identity.")
    source = Path(str(payload.get("source_path")))
    parent_backup = Path(str(parent.get("backup_path")))
    expected_backup = parent_backup.parent / f"undo-{operation_id}" / source.name
    # 0.7.60: the bounded name, or the pre-0.7.60 one an earlier release journaled.
    expected_staged = {
        str(path) for path in artwork_undo_staging_paths(source, cast(str, operation_id))
    }
    if (
        payload.get("backup_path") != str(expected_backup)
        or payload.get("staged_path") not in expected_staged
    ):
        raise ValueError("Artwork Undo operation paths are not canonically derived.")


def _validate_operation_id(value: object) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 32
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError("Artwork operation identity must be 32 lowercase hexadecimal characters.")


def _as_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Artwork event timestamps must be timezone-aware.")
    return value.astimezone(UTC)


def _from_database_time(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
