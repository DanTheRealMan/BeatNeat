"""Append-only coordination events for bounded multi-file tag/path transactions."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal, cast

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.home_overview_repository import HomeOverviewRepository
from beatneat.db.models import (
    BulkFileTransactionEventModel,
    FileTransactionEventModel,
    PendingFileRecoveryModel,
)
from beatneat.db.pending_file_recovery import attention_heads

BulkFileTransactionKind = Literal["bulk_file_apply", "bulk_file_undo"]
BulkFileEventType = Literal[
    "INTENT_RECORDED",
    "MEMBER_COMMITTED",
    "COMPENSATION_INTENT",
    "MEMBER_ROLLED_BACK",
    "MEMBER_UNDONE",
    "COMMITTED",
    "ROLLED_BACK",
    "RECOVERED_ROLLED_BACK",
    "RECOVERED_COMMITTED",
    "RECOVERY_REQUIRED",
]

# 0.7.78 (migration 0068): a later event names the intent's lists it shares here.
COMPACT_KEY: Final = "same_as_intent"
IDENTITY_LIST_KEYS: Final = ("manifest_ids", "member_operation_ids")

_TERMINAL = frozenset(
    {
        "COMMITTED",
        "ROLLED_BACK",
        "RECOVERED_ROLLED_BACK",
        "RECOVERED_COMMITTED",
        "RECOVERY_REQUIRED",
    }
)
_FAILED_UNDO_CLAIMS = frozenset({"ROLLED_BACK", "RECOVERED_ROLLED_BACK"})
_ALLOWED: dict[tuple[BulkFileTransactionKind, str | None], frozenset[str]] = {
    ("bulk_file_apply", None): frozenset({"INTENT_RECORDED"}),
    ("bulk_file_apply", "INTENT_RECORDED"): frozenset(
        {"MEMBER_COMMITTED", "COMPENSATION_INTENT", "ROLLED_BACK", "RECOVERY_REQUIRED"}
    ),
    ("bulk_file_apply", "MEMBER_COMMITTED"): frozenset(
        {
            "MEMBER_COMMITTED",
            "COMMITTED",
            "RECOVERED_COMMITTED",
            "COMPENSATION_INTENT",
            "RECOVERY_REQUIRED",
        }
    ),
    ("bulk_file_apply", "COMPENSATION_INTENT"): frozenset(
        {"MEMBER_ROLLED_BACK", "ROLLED_BACK", "RECOVERY_REQUIRED"}
    ),
    ("bulk_file_apply", "MEMBER_ROLLED_BACK"): frozenset(
        {"MEMBER_ROLLED_BACK", "ROLLED_BACK", "RECOVERED_ROLLED_BACK", "RECOVERY_REQUIRED"}
    ),
    ("bulk_file_apply", "RECOVERY_REQUIRED"): frozenset({"RECOVERY_REQUIRED"}),
    ("bulk_file_undo", None): frozenset({"INTENT_RECORDED"}),
    ("bulk_file_undo", "INTENT_RECORDED"): frozenset(
        {"MEMBER_UNDONE", "RECOVERED_COMMITTED", "RECOVERY_REQUIRED"}
    ),
    ("bulk_file_undo", "MEMBER_UNDONE"): frozenset(
        {"MEMBER_UNDONE", "COMMITTED", "RECOVERED_COMMITTED", "RECOVERY_REQUIRED"}
    ),
    ("bulk_file_undo", "RECOVERY_REQUIRED"): frozenset({"RECOVERED_COMMITTED"}),
}


@dataclass(frozen=True, slots=True)
class BulkFileTransactionEvent:
    sequence: int
    operation_id: str
    event_index: int
    parent_operation_id: str | None
    transaction_kind: BulkFileTransactionKind
    event_type: BulkFileEventType
    payload: dict[str, object]
    occurred_at: datetime


class BulkFileTransactionEventStore:
    """Persist legal batch transitions while keeping every event immutable."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @property
    def session_factory(self) -> sessionmaker[Session]:
        """The sessions this store reads and writes through (0.8.65: whether this process writes
        that database decides how a batch Undo's running mark counts)."""

        return self._session_factory

    def append(
        self,
        *,
        operation_id: str,
        transaction_kind: BulkFileTransactionKind,
        event_type: BulkFileEventType,
        payload: dict[str, object],
        parent_operation_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> BulkFileTransactionEvent:
        _validate_operation_id(operation_id)
        if parent_operation_id is not None:
            _validate_operation_id(parent_operation_id)
        document = _encode_payload(payload)
        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        with self._session_factory.begin() as session:
            models = tuple(
                session.scalars(
                    select(BulkFileTransactionEventModel)
                    .where(BulkFileTransactionEventModel.operation_id == operation_id)
                    .order_by(BulkFileTransactionEventModel.event_index.asc())
                )
            )
            previous = models[-1] if models else None
            previous_type = None if previous is None else previous.event_type
            if event_type not in _ALLOWED.get((transaction_kind, previous_type), frozenset()):
                raise ValueError(
                    "Illegal bulk file transaction transition: "
                    f"{previous_type!r} -> {event_type!r}."
                )
            intent_payload = _intent_payload(models)
            if previous is not None:
                previous_payload = expand_payload(
                    json.loads(previous.payload_document), intent_payload
                )
                if (
                    previous.transaction_kind != transaction_kind
                    or previous.parent_operation_id != parent_operation_id
                    or previous_payload.get("plan_id") != payload.get("plan_id")
                    or previous_payload.get("manifest_ids") != payload.get("manifest_ids")
                ):
                    raise ValueError(
                        "Bulk transaction identity fields cannot change between events."
                    )
                # 0.7.78 (migration 0068): name the intent's lists instead of repeating them.
                if previous_type == "RECOVERY_REQUIRED" and transaction_kind == "bulk_file_undo":
                    if (
                        previous_payload != payload
                        or intent_payload is None
                        or payload.get("recovery_resolution") is not None
                        or _restored_members(session, parent_operation_id, intent_payload, payload)
                        != payload["member_count"]
                    ):
                        raise ValueError("Bulk Undo requires every exact restore to be committed.")
                    document = previous.payload_document
                else:
                    compact = compact_payload(payload, intent_payload)
                    if compact is not None:
                        document = _encode_document(compact)
            else:
                self._validate_parent(
                    session,
                    transaction_kind=transaction_kind,
                    parent_operation_id=parent_operation_id,
                )
            model = BulkFileTransactionEventModel(
                operation_id=operation_id,
                event_index=len(models) + 1,
                parent_operation_id=parent_operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                payload_document=document,
                occurred_at=timestamp,
            )
            session.add(model)
            session.flush()
            return _event(model, intent_payload)

    @staticmethod
    def _validate_parent(
        session: Session,
        *,
        transaction_kind: BulkFileTransactionKind,
        parent_operation_id: str | None,
    ) -> None:
        if transaction_kind == "bulk_file_apply":
            if parent_operation_id is not None:
                raise ValueError("Bulk Apply cannot have a parent transaction.")
            return
        if parent_operation_id is None:
            raise ValueError("Bulk Undo requires a parent Apply transaction.")
        parent_models = tuple(
            session.scalars(
                select(BulkFileTransactionEventModel)
                .where(BulkFileTransactionEventModel.operation_id == parent_operation_id)
                .order_by(BulkFileTransactionEventModel.event_index.asc())
            )
        )
        if (
            not parent_models
            or parent_models[-1].transaction_kind != "bulk_file_apply"
            or parent_models[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
        ):
            raise ValueError("Bulk Undo parent must be a committed Bulk Apply transaction.")
        undo_models = tuple(
            session.scalars(
                select(BulkFileTransactionEventModel).where(
                    BulkFileTransactionEventModel.transaction_kind == "bulk_file_undo",
                    BulkFileTransactionEventModel.parent_operation_id == parent_operation_id,
                )
            )
        )
        latest = {model.operation_id: model for model in undo_models}.values()
        if any(model.event_type not in _FAILED_UNDO_CLAIMS for model in latest):
            raise ValueError("Bulk Apply already has an active or completed Undo.")

    def require_undo_available(self, operation_id: str) -> None:
        """Check the group before restoring its first cover. Intent checks it again."""
        with self._session_factory() as session:
            self._validate_parent(
                session, transaction_kind="bulk_file_undo", parent_operation_id=operation_id
            )

    def load_transaction(self, operation_id: str) -> tuple[BulkFileTransactionEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(BulkFileTransactionEventModel)
                    .where(BulkFileTransactionEventModel.operation_id == operation_id)
                    .order_by(BulkFileTransactionEventModel.event_index.asc())
                )
            )
        intent_payload = _intent_payload(models)
        return tuple(_event(model, intent_payload) for model in models)

    def list_incomplete(self, *, limit: int = 100) -> tuple[BulkFileTransactionEvent, ...]:
        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Incomplete bulk transaction limit must be between 1 and 1000.")
        latest_sequences = select(PendingFileRecoveryModel.event_sequence).where(
            PendingFileRecoveryModel.family == "bulk", PendingFileRecoveryModel.volume == ""
        )
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(BulkFileTransactionEventModel)
                    .where(
                        BulkFileTransactionEventModel.sequence.in_(latest_sequences),
                        BulkFileTransactionEventModel.event_type.not_in(_TERMINAL),
                    )
                    .order_by(BulkFileTransactionEventModel.sequence.asc())
                    .limit(limit)
                )
            )
            intents = _intents_of(session, models)
        return tuple(_event(model, intents.get(model.operation_id)) for model in models)

    def list_attention(self, *, limit: int = 1000) -> tuple[BulkFileTransactionEvent, ...]:
        """Return each batch whose latest state still needs recovery reconciliation."""

        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Attention event limit must be between 1 and 1000.")
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(BulkFileTransactionEventModel).from_statement(
                        attention_heads(BulkFileTransactionEventModel)
                    ),
                    {"limit": limit},
                )
            )
            intents = _intents_of(session, models)
        return tuple(_event(model, intents.get(model.operation_id)) for model in models)

    def list_recent(
        self,
        *,
        limit: int = 100,
        sort_column: int = 1,
        descending: bool = True,
    ) -> tuple[BulkFileTransactionEvent, ...]:
        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Recent bulk event limit must be between 1 and 1000.")
        sort_expressions = (
            BulkFileTransactionEventModel.event_type,
            BulkFileTransactionEventModel.occurred_at,
            BulkFileTransactionEventModel.transaction_kind,
            func.json_extract(BulkFileTransactionEventModel.payload_document, "$.member_count"),
            BulkFileTransactionEventModel.operation_id,
            BulkFileTransactionEventModel.parent_operation_id,
        )
        if isinstance(sort_column, bool) or not 0 <= sort_column < len(sort_expressions):
            raise ValueError("Bulk transaction sort column is invalid.")
        primary = sort_expressions[sort_column]
        ordered = primary.desc() if descending else primary.asc()
        with self._session_factory() as session:
            # 0.7.74: order the sequences first and load only the chosen rows whole: sorting
            # whole rows (each batch's member manifests) took 4.7 s a call on production
            # (33,601 events; the Activity drawer asks three times at start), 0.6 s this way.
            sequences = tuple(
                session.scalars(
                    select(BulkFileTransactionEventModel.sequence)
                    .order_by(ordered, BulkFileTransactionEventModel.sequence.desc())
                    .limit(limit)
                )
            )
            loaded = {
                model.sequence: model
                for model in session.scalars(
                    select(BulkFileTransactionEventModel).where(
                        BulkFileTransactionEventModel.sequence.in_(sequences)
                    )
                )
            }
            intents = _intents_of(session, loaded.values())
        return tuple(
            _event(loaded[sequence], intents.get(loaded[sequence].operation_id))
            for sequence in sequences
            if sequence in loaded
        )

    def latest_undoable_apply(self) -> BulkFileTransactionEvent | None:
        # 0.7.74: only the chosen event is loaded whole. 0.8.33: the rule is read from the
        # newest event back, stopping at the answer (db/undo_eligibility's
        # newest_undoable_sequence), not over five columns of every event.
        model = BulkFileTransactionEventModel
        with self._session_factory() as session:
            sequence = HomeOverviewRepository(session).undoable_sequence("bulk")
            if sequence is None:
                return None
            chosen = session.get(model, sequence)
            intents = {} if chosen is None else _intents_of(session, (chosen,))
        return None if chosen is None else _event(chosen, intents.get(chosen.operation_id))


def restored_members(session: Session, event: BulkFileTransactionEvent) -> int:
    """Count only the requested restores against their own committed Apply members."""
    intent = session.scalar(
        select(BulkFileTransactionEventModel).where(
            BulkFileTransactionEventModel.operation_id == event.operation_id,
            BulkFileTransactionEventModel.event_index == 1,
        )
    )
    if intent is None or intent.transaction_kind != "bulk_file_undo":
        return 0
    return _restored_members(
        session, intent.parent_operation_id, json.loads(intent.payload_document), event.payload
    )


def _restored_members(
    session: Session, parent_id: str | None, intent: dict[str, object], payload: dict[str, object]
) -> int:
    model = BulkFileTransactionEventModel
    parent = session.scalar(
        select(model)
        .where(model.operation_id == parent_id)
        .order_by(model.event_index.desc())
        .limit(1)
    )
    first = session.scalar(
        select(model).where(model.operation_id == parent_id, model.event_index == 1)
    )
    if (
        first is None
        or parent is None
        or parent.transaction_kind != "bulk_file_apply"
        or parent.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
    ):
        return 0
    original = json.loads(first.payload_document)
    committed = expand_payload(json.loads(parent.payload_document), original)
    for key in ("plan_id", "member_count", *IDENTITY_LIST_KEYS):
        if not (original.get(key) == committed.get(key) == intent.get(key) == payload.get(key)):
            return 0
    members, undos = intent.get("member_operation_ids"), intent.get("undo_operation_ids")
    if (
        not isinstance(members, list)
        or not isinstance(undos, list)
        or not 2 <= len(members) <= 256
        or len(members) != len(undos)
        or not all(_is_operation_id(op) for op in members + undos)
        or len(set(members + undos)) != len(members) * 2
        or undos != payload.get("undo_operation_ids")
    ):
        return 0
    file = FileTransactionEventModel
    latest = (
        select(file.operation_id, func.max(file.event_index))
        .where(file.operation_id.in_(members + undos))
        .group_by(file.operation_id)
    )
    # The pair is essential. Different members can have different event counts.
    rows = session.execute(
        select(
            file.operation_id, file.transaction_kind, file.parent_operation_id, file.event_type
        ).where(tuple_(file.operation_id, file.event_index).in_(latest))
    )
    done, closed, stopped = ("COMMITTED", "RECOVERED_COMMITTED"), set(), set()
    begun = set()
    for op, kind, parent_op, state in rows:
        begun.add(op)
        if state in done:
            closed.add((op, kind, parent_op))
        elif state in ("ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"):
            stopped.add((op, kind, parent_op))
    # A recorded Undo that closed without writing its song, or that never began, may have
    # another one in its place.
    retried = [
        member
        for member, undo in zip(members, undos, strict=True)
        if undo not in begun or (undo, "file_undo", member) in stopped
    ]
    later = (
        set(
            session.scalars(
                select(file.parent_operation_id).where(
                    file.transaction_kind == "file_undo",
                    file.parent_operation_id.in_(retried),
                    file.event_type.in_(done),
                )
            )
        )
        if retried
        else set()
    )
    return sum(
        (member, "file_apply", None) in closed
        and ((undo, "file_undo", member) in closed or member in later)
        for member, undo in zip(members, undos, strict=True)
    )


def _encode_payload(payload: object) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Bulk file transaction payload must be a JSON object.")
    required = {"plan_id", "manifest_ids", "member_operation_ids", "member_count"}
    if not required.issubset(payload):
        raise ValueError("Bulk file transaction payload is incomplete.")
    plan_id = payload.get("plan_id")
    manifest_ids = payload.get("manifest_ids")
    member_operation_ids = payload.get("member_operation_ids")
    member_count = payload.get("member_count")
    if (
        not _is_digest(plan_id)
        or not isinstance(manifest_ids, list)
        or not 2 <= len(manifest_ids) <= 256
        or len(set(manifest_ids)) != len(manifest_ids)
        or any(not _is_digest(value) for value in manifest_ids)
        or not isinstance(member_operation_ids, list)
        or len(member_operation_ids) != len(manifest_ids)
        or len(set(member_operation_ids)) != len(member_operation_ids)
        or any(not _is_operation_id(value) for value in member_operation_ids)
        or member_count != len(manifest_ids)
    ):
        raise ValueError("Bulk file transaction payload identity is invalid.")
    undo_operation_ids = payload.get("undo_operation_ids")
    if undo_operation_ids is not None and (
        not isinstance(undo_operation_ids, list)
        or len(undo_operation_ids) != len(manifest_ids)
        or len(set(undo_operation_ids)) != len(undo_operation_ids)
        or any(not _is_operation_id(value) for value in undo_operation_ids)
    ):
        raise ValueError("Bulk Undo operation identity is invalid.")
    compensation_ids = payload.get("compensation_operation_ids")
    if compensation_ids is not None and (
        not isinstance(compensation_ids, list)
        or len(compensation_ids) > len(manifest_ids)
        or len(set(compensation_ids)) != len(compensation_ids)
        or any(not _is_operation_id(value) for value in compensation_ids)
    ):
        raise ValueError("Bulk compensation operation identity is invalid.")
    try:
        document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except (TypeError, ValueError) as exc:
        raise ValueError("Bulk file transaction payload must contain only JSON values.") from exc
    if len(document) > 131_072 or "\x00" in document:
        raise ValueError("Bulk file transaction payload is too large or contains NUL.")
    return document


def _encode_document(document: dict[str, object]) -> str:
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if len(text) > 131_072 or "\x00" in text:
        raise ValueError("Bulk file transaction payload is too large or contains NUL.")
    return text


def compact_payload(
    payload: dict[str, object], intent: dict[str, object] | None
) -> dict[str, object] | None:
    """A later event's compact form: its lists equal to the intent's named, not repeated.

    0.7.78 (migration 0068): ``"same_as_intent"`` names every list (``manifest_ids``,
    ``member_operation_ids`` and any other equal list) the reader takes from the intent. None
    when the identity lists differ from the intent's (the event is stored whole).
    """

    if intent is None:
        return None
    named = sorted(
        key
        for key, value in payload.items()
        if isinstance(value, list)
        and key not in {"plan_id", "member_count", COMPACT_KEY}
        and intent.get(key) == value
    )
    if not all(key in named for key in IDENTITY_LIST_KEYS):
        return None
    compact: dict[str, object] = {key: value for key, value in payload.items() if key not in named}
    compact[COMPACT_KEY] = named
    return compact


def expand_payload(
    payload: dict[str, object], intent: dict[str, object] | None
) -> dict[str, object]:
    """An event's whole document: a compact event with its intent's lists put back."""

    named = payload.get(COMPACT_KEY)
    if named is None:
        return payload
    if intent is None or not isinstance(named, list):
        raise ValueError("A compact bulk file event has no intent to read its lists from.")
    expanded = {key: value for key, value in payload.items() if key != COMPACT_KEY}
    for key in named:
        if not isinstance(key, str) or key not in intent:
            raise ValueError("A compact bulk file event names a list its intent lacks.")
        expanded[key] = intent[key]
    return expanded


def _intent_payload(
    models: tuple[BulkFileTransactionEventModel, ...],
) -> dict[str, object] | None:
    if not models or models[0].event_index != 1:
        return None
    payload = json.loads(models[0].payload_document)
    return payload if isinstance(payload, dict) else None


def _intents_of(
    session: Session, models: Iterable[BulkFileTransactionEventModel]
) -> dict[str, dict[str, object]]:
    """The intent payloads of the operations whose compact events are among ``models``."""

    wanted = {
        model.operation_id
        for model in models
        if model.event_index != 1 and COMPACT_KEY in model.payload_document
    }
    intents: dict[str, dict[str, object]] = {}
    for model in models:
        if model.event_index == 1 and model.operation_id in wanted:
            payload = json.loads(model.payload_document)
            if isinstance(payload, dict):
                intents[model.operation_id] = payload
    missing = sorted(wanted - set(intents))
    for start in range(0, len(missing), 500):
        for intent in session.scalars(
            select(BulkFileTransactionEventModel).where(
                BulkFileTransactionEventModel.operation_id.in_(missing[start : start + 500]),
                BulkFileTransactionEventModel.event_index == 1,
            )
        ):
            payload = json.loads(intent.payload_document)
            if isinstance(payload, dict):
                intents[intent.operation_id] = payload
    return intents


def _event(
    model: BulkFileTransactionEventModel, intent: dict[str, object] | None = None
) -> BulkFileTransactionEvent:
    payload = json.loads(model.payload_document)
    if not isinstance(payload, dict):
        raise ValueError("Bulk file transaction payload is not an object.")
    if model.event_index != 1:
        payload = expand_payload(payload, intent)
    return BulkFileTransactionEvent(
        sequence=model.sequence,
        operation_id=model.operation_id,
        event_index=model.event_index,
        parent_operation_id=model.parent_operation_id,
        transaction_kind=cast(BulkFileTransactionKind, model.transaction_kind),
        event_type=cast(BulkFileEventType, model.event_type),
        payload=payload,
        occurred_at=(
            model.occurred_at.replace(tzinfo=UTC)
            if model.occurred_at.tzinfo is None
            else model.occurred_at.astimezone(UTC)
        ),
    )


def _validate_operation_id(value: object) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 32
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError("Operation identity must be 32 lowercase hexadecimal characters.")


def _is_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _is_operation_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 32
        and all(character in "0123456789abcdef" for character in value)
    )
