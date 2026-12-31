"""Full Auto uses Review's run index. An index entry alone never proves a write."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.bulk_write_runs import _RECORD_FILE, BulkWriteRuns
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    WorkflowActivityEventModel,
)

_current: ContextVar[str | None] = ContextVar("full_auto_run", default=None)
type Journal = (
    type[FileTransactionEventModel]
    | type[FilenameRenameEventModel]
    | type[ArtworkTransactionEventModel]
)
_KINDS: dict[str, Journal] = {
    "file_apply": FileTransactionEventModel,
    "filename_apply": FilenameRenameEventModel,
    "artwork_apply": ArtworkTransactionEventModel,
}
_COMMITTED = ("COMMITTED", "RECOVERED_COMMITTED")


@contextmanager
def recording() -> Iterator[None]:
    token = _current.set(None)
    try:
        yield
    finally:
        _current.reset(token)


_group: ContextVar[str | None] = ContextVar("full_auto_group", default=None)


@contextmanager
def group(operation: str) -> Iterator[None]:
    """The selection owns the single STARTED and terminal event across its parts."""
    token = _group.set(operation)
    try:
        yield
    finally:
        _group.reset(token)


def current_group() -> str | None:
    return _group.get()


def active() -> bool:
    return _current.get() is not None


def started(operation: str) -> None:
    _current.set(operation)


def _label(run: str, operation: str, kind: str, stamp: str) -> str:
    identity = sha256(f"{run}/{operation}/{kind}/{stamp}".encode()).hexdigest()[:32]
    return f"auto/{kind}/{identity}"


def link_intent(session: Session, operation: str, kind: str, at: datetime) -> None:
    """The child's intent and membership either both commit, or neither does."""
    run = _current.get()
    if not run or kind not in _KINDS:
        return
    stamp = at.astimezone(UTC).isoformat()
    result = session.execute(
        _RECORD_FILE,
        dict(run=run, chunk=operation, provider=_label(run, operation, kind, stamp), created=stamp),
    )
    if getattr(result, "rowcount", 0) != 1:
        raise ValueError("This change already belongs to another run.")


@dataclass(frozen=True)
class AutoWrite:
    operation: str
    kind: str
    paths: tuple[str, ...]
    back: bool


def writes(factory: sessionmaker[Session], run: str) -> list[AutoWrite]:
    """Reconcile with both journals, including a recovered commit and individual Undos."""
    chunks = BulkWriteRuns(factory).chunks(run)
    if not chunks or not chunks[0].provider.startswith("auto/"):
        return []
    from sqlalchemy import case

    groups: dict[str, list[str]] = {}
    paths_by_id: dict[str, tuple[str, ...]] = {}
    stamps = {}
    back: set[str] = set()
    committed: set[str] = set()
    with factory() as session:
        if not session.scalar(
            select(WorkflowActivityEventModel.sequence).where(
                WorkflowActivityEventModel.operation_id == run,
                WorkflowActivityEventModel.operation_kind == "full_auto",
                WorkflowActivityEventModel.event_type == "STARTED",
            )
        ):
            return []
        for position, chunk in enumerate(chunks):
            op = chunk.chunk_operation_id
            kind = chunk.provider.split("/")[1] if "/" in chunk.provider else ""
            journal = _KINDS.get(kind)
            if (
                journal is None
                or chunk.position != position
                or chunk.provider != _label(run, op, kind, chunk.created_at)
            ):
                raise ValueError("The saved list of Full Auto changes has changed. Check Activity.")
            groups.setdefault(kind, []).append(op)
            stamps[op] = chunk.created_at
        for kind, operations in groups.items():
            journal = _KINDS[kind]
            for offset in range(0, len(operations), 400):
                page = operations[offset : offset + 400]
                rows = session.execute(
                    select(
                        journal.operation_id,
                        journal.event_type,
                        journal.occurred_at,
                        case((journal.event_index == 1, journal.payload_document)),
                    ).where(
                        journal.operation_id.in_(page),
                        journal.transaction_kind == kind,
                        (journal.event_index == 1) | journal.event_type.in_(_COMMITTED),
                    )
                )
                for op, event, at, document in rows:
                    if event in _COMMITTED:
                        committed.add(op)
                    if document is None:
                        continue
                    if at.replace(tzinfo=UTC).isoformat() != stamps[op]:
                        raise ValueError("The saved change does not match the original file check.")
                    payload = json.loads(document)
                    if kind == "filename_apply":
                        paths_by_id[op] = tuple(
                            member["source"]["path"]
                            for member in json.loads(payload["plan_document"])["members"]
                        )
                    else:
                        paths_by_id[op] = (
                            payload["source" if kind == "file_apply" else "source_path"],
                        )
                back.update(
                    str(item)
                    for item in session.scalars(
                        select(journal.parent_operation_id).where(
                            journal.parent_operation_id.in_(page),
                            journal.event_type.in_(_COMMITTED),
                        )
                    )
                )
    if len(paths_by_id) != len(chunks):
        raise ValueError("A saved Full Auto change is missing. Check Activity.")
    result = [
        AutoWrite(op, chunk.provider.split("/")[1], paths_by_id[op], op in back)
        for chunk in chunks
        if (op := chunk.chunk_operation_id) in committed
    ]
    return result


def remember_approval(session: Session, operation: str, path: Path, candidate: str) -> None:
    """Remember which approval needed only this move. This is never write authority."""
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.db.review_runs import _row

    if _current.get() and candidate:
        approval = IdentificationReviewRepository(session).get_approved_decision(path, candidate)
        if approval is not None:
            session.add(_row("auto.move." + operation, {"decision": approval.id}))


def project_move(session: Session, operation: str, *, undo: bool) -> None:
    """Only a journal commitment closes the proposal. Undo grants no new approval."""
    from beatneat.db.models import (
        AppSettingModel,
        IdentificationCandidateModel,
        InventoryRecordModel,
        ReviewDecisionModel,
    )
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.domain.pipeline import ReviewState

    row = session.get(AppSettingModel, "auto.move." + operation)
    if row is None:
        return
    decision = session.scalar(
        select(ReviewDecisionModel).where(
            ReviewDecisionModel.id == json.loads(row.value)["decision"]
        )
    )
    if decision is None or not decision.candidate_id:
        return
    song = session.get(InventoryRecordModel, decision.inventory_record_id)
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    if song is None or candidate is None or song.id != candidate.inventory_record_id:
        return
    if undo:
        if candidate.status == "applied" and song.review_state == ReviewState.NOT_READY.value:
            candidate.status = "proposed"
            song.review_state = ReviewState.REQUIRED.value
        session.delete(row)
    elif (
        candidate.status == "selected"
        and song.review_state == ReviewState.APPROVED.value
        and IdentificationReviewRepository(session).mark_decision_applied(
            Path(song.path), decision_id=decision.id
        )
    ):
        song.review_state = ReviewState.NOT_READY.value


def latest(
    factory: sessionmaker[Session], *, without_move: str | None = None
) -> tuple[str, str | None]:
    """Read the journals again at the click. Look past only the Apply's own linked move
    when checking for changes between the tags and the move."""
    from beatneat.db.home_overview_repository import HomeOverviewRepository

    choices = []
    with factory() as session:
        repository = HomeOverviewRepository(session)
        for name, model in (
            ("file", FileTransactionEventModel),
            ("filename", FilenameRenameEventModel),
            ("artwork", ArtworkTransactionEventModel),
        ):
            sequence = repository.undoable_sequence(
                name, excluding=without_move if name == "filename" else None
            )
            if sequence is not None:
                row = session.execute(
                    select(model.occurred_at, model.operation_id).where(model.sequence == sequence)
                ).one()
                choices.append((row[0], row[1], name))
    if not choices:
        return "", None
    for _, operation, name in sorted(choices, reverse=True):
        groups = BulkWriteRuns(factory)
        run = groups.run_of(operation)
        if run and groups.chunks(run)[0].provider.startswith("auto/"):
            return operation, run
        if name != "artwork":
            return operation, None
    return "", None
