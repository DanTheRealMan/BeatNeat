"""Append-only persistence for managed-tag and standardized-path transactions."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.failure_detail import FAILURE_KEY, validate_failure_document
from beatneat.application.interrupted_stage import InterruptedStageDisposal
from beatneat.application.mutation_plan import (
    MutationManifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
    undo_safety_paths,
    undo_staging_paths,
)
from beatneat.application.playlists_left import PLAYLISTS_LEFT, playlists_left_from
from beatneat.application.removal_settling import DELETE_PENDING, SOURCE_REMOVAL_KEY
from beatneat.config import UserSettings
from beatneat.db.home_overview_repository import HomeOverviewRepository
from beatneat.db.identification_carry import PRIOR_EVIDENCE
from beatneat.db.models import (
    FileTransactionEventModel,
    PendingFileRecoveryModel,
    ReviewDecisionModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.pending_file_recovery import attention_heads
from beatneat.db.recovery_resolution_fields import (
    FILE_RESOLUTIONS,
    MARKED_RESOLVED,
    RESOLUTION_FACTS_KEY,
    SUPERSEDING_KINDS,
    validate_resolution_facts,
)
from beatneat.db.written_twin_repository import ByteEvent, WrittenTwinRepository
from beatneat.domain.identification import INBOX_WRITE_PROVIDER

if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import WithJournal
    from beatneat.application.playlist_file_updates import PlaylistEdit
    from beatneat.domain.playlist_files import PlaylistEntryChange

FileTransactionKind = Literal["file_apply", "file_undo"]
# 0.7.51: the payload field recording the staged copy recovery set aside for an Apply
# interrupted at its intent (``application.interrupted_stage``).
INTERRUPTED_STAGE_KEY = "interrupted_stage"
# 0.7.54: the source's tags, compactly (``audio.tag_preservation.before_state_document``), on
# the PREPARED event of an Apply, so a loss stays recoverable without a retained backup.
TAG_BEFORE_STATE_KEY = "tag_before_state"
# 0.8.64 (bus 0120): the payload key of the tag fields a write sets (application/media_fields_set).
MEDIA_FIELDS_SET_KEY = "media_fields_set"
MAXIMUM_PAYLOAD_CHARACTERS: Final = 65_536
# The decision a file Apply event consumes, in its indexed column (migration 0091; index
# ix_file_event_apply_decision_id). 0.8.36 (part JX, migration 0096): every event has it (the
# migration filled the older ones and trigger trg_file_event_lookup_columns refuses an event
# without it), so it is the only way the decision is looked up; the JSON expression index of
# 0064 indexed NULL for every compressed payload and was dropped.
APPLY_DECISION_COLUMN = "manifest_decision_id"
APPLY_DECISION_INDEX = "ix_file_event_apply_decision_id"
# The sequences of one decision's file Apply events: the partial index alone (the kind a
# literal, so SQLite proves the index's condition; INDEXED BY, so no statistics plan otherwise).
_DECISION_EVENTS_SQL = (
    f"SELECT sequence FROM file_transaction_events INDEXED BY {APPLY_DECISION_INDEX} "  # nosec B608 # fixed module literals
    f"WHERE transaction_kind = 'file_apply' AND {APPLY_DECISION_COLUMN} = :decision_id"
)
# The most files one transaction of a run writes (``isolated_writes.CHUNK_SIZE``).
_ONE_TRANSACTION: Final = 64
FileEventType = Literal[
    "INTENT_RECORDED",
    "PREPARED",
    "PROMOTION_INTENT",
    "TARGET_PROMOTED",
    "SOURCE_REMOVAL_INTENT",
    "FILESYSTEM_COMMITTED",
    "PROJECTION_INTENT",
    "PROJECTION_UPDATED",
    "RECOVERY_INTENT",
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

_ALLOWED: dict[str | None, frozenset[str]] = {
    None: frozenset({"INTENT_RECORDED"}),
    "INTENT_RECORDED": frozenset(
        {"PREPARED", "ABORTED", "ROLLED_BACK", "RECOVERY_INTENT", "RECOVERY_REQUIRED"}
    ),
    "PREPARED": frozenset({"PROMOTION_INTENT", "ABORTED", "RECOVERY_INTENT", "RECOVERY_REQUIRED"}),
    "PROMOTION_INTENT": frozenset(
        {
            "FILESYSTEM_COMMITTED",
            "TARGET_PROMOTED",
            "ROLLED_BACK",
            "RECOVERY_INTENT",
            "RECOVERY_REQUIRED",
        }
    ),
    "TARGET_PROMOTED": frozenset(
        {"SOURCE_REMOVAL_INTENT", "ROLLED_BACK", "RECOVERY_INTENT", "RECOVERY_REQUIRED"}
    ),
    "SOURCE_REMOVAL_INTENT": frozenset(
        {"FILESYSTEM_COMMITTED", "ROLLED_BACK", "RECOVERY_INTENT", "RECOVERY_REQUIRED"}
    ),
    "FILESYSTEM_COMMITTED": frozenset({"PROJECTION_INTENT", "RECOVERY_REQUIRED"}),
    "PROJECTION_INTENT": frozenset({"PROJECTION_UPDATED", "RECOVERY_REQUIRED"}),
    "PROJECTION_UPDATED": frozenset({"COMMITTED", "RECOVERY_REQUIRED"}),
    "RECOVERY_INTENT": frozenset(
        {"FILESYSTEM_COMMITTED", "RECOVERED_NOT_PROMOTED", "RECOVERY_REQUIRED"}
    ),
    "RECOVERY_REQUIRED": frozenset({"RECOVERY_INTENT"}),
}


class ReviewAuthorityError(ValueError):
    """A file Apply without its exact durable Review authority (0.8.62: ``problem`` says which
    part differs, in plain words: "its approval writes no genre, but this Apply would write
    "BadMusic"")."""

    def __init__(self, problem: str) -> None:
        super().__init__(
            f"File Apply lacks the exact immutable Review execution snapshot: {problem}."
        )
        self.problem = problem


@dataclass(frozen=True, slots=True)
class FileTransactionEvent:
    sequence: int
    operation_id: str
    event_index: int
    parent_operation_id: str | None
    transaction_kind: FileTransactionKind
    event_type: FileEventType
    payload: dict[str, object]
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class _RunPlaylistEdits:
    """0.9.9: the shared playlist edits of a run's transactions (``chunks``), each with its file
    write, and of the files written next after them."""

    chunks: tuple[str, ...]
    by_chunk: dict[str, tuple[tuple[str, PlaylistEdit], ...]]
    following: tuple[tuple[str, PlaylistEdit], ...]


class FileTransactionEventStore:
    """Record legal file transaction transitions as immutable rows."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        # 0.9.9: the shared playlist edits of the last run asked for (``shared_playlist_lines``).
        # A committed file's plan never changes.
        self._run_playlists = _RunPlaylistEdits((), {}, ())

    @property
    def session_factory(self) -> sessionmaker[Session]:
        return self._session_factory

    def shared_playlist_lines(
        self,
        operation_id: str,
        edit: PlaylistEdit,
        *,
        newest: bool = False,
        keep: WithJournal | None = None,
    ) -> tuple[PlaylistEntryChange, ...]:
        """0.9.9: the lines the other transactions of the same run (``bulk_write_runs``) have in
        a playlist the file write ``operation_id`` shares with them: the entries of each edit
        that names the same playlist as the same preview read it (``edit.shared_base``).

        A transaction that committed just before the program ended isn't in that record. When
        one changed this playlist after the run's others, its lines can't be told apart from
        another program's, so this raises and says which change to undo first. 0.9.10:
        ``newest`` asks for that alone, for any newer change of BeatNeat, once the playlist is
        known to hold something else than it should."""

        from beatneat.application.companion_files import CompanionFileError
        from beatneat.db.bulk_write_runs import BulkWriteRuns
        from beatneat.db.inventory_scope import normalize_path
        from beatneat.db.newer_playlist_changes import require_newest_playlist_change

        committed = self.load_transaction(operation_id)
        if not committed:
            return ()
        if keep is not None:
            keep(self._session_factory, committed[-1].occurred_at)
            return ()
        if newest:
            require_newest_playlist_change(self._session_factory, edit, committed[-1].occurred_at)
        if newest or edit.shared_base is None:
            return ()
        runs = BulkWriteRuns(self._session_factory)
        own = runs.chunk_with_member(operation_id, committed[-1].occurred_at)
        run_id = None if own is None else runs.run_of(own)
        if run_id is None:
            return ()
        chunks = tuple(chunk.chunk_operation_id for chunk in runs.chunks(run_id))
        if self._run_playlists.chunks != chunks:
            self._run_playlists = _RunPlaylistEdits(
                chunks,
                {
                    chunk: self._shared_playlist_edits(runs.member_operations([chunk]))
                    for chunk in chunks
                },
                self._shared_playlist_edits(self._written_after(runs.member_operations([*chunks]))),
            )
        key = normalize_path(edit.path)

        def same(other: PlaylistEdit) -> bool:
            return other.shared_base == edit.shared_base and normalize_path(other.path) == key

        newer = [item for item, other in self._run_playlists.following if same(other)]
        if newer and not runs.undone_operations(newer).issuperset(newer):
            raise CompanionFileError(
                "Undo the newer change of these songs first. It also changed the playlist "
                f'"{edit.path.name}".'
            )
        return tuple(
            entry
            for chunk, edits in self._run_playlists.by_chunk.items()
            if chunk != own
            for _operation, other in edits
            if same(other)
            for entry in other.entries
        )

    def _written_after(self, operation_ids: list[str]) -> list[str]:
        """The files written next after a run's recorded ones: the transaction that the program
        didn't get to record is among them, if there is one."""

        event = FileTransactionEventModel
        committed = event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED"))
        with self._session_factory() as session:
            last = max(
                (
                    int(value or 0)
                    for group in batched(operation_ids, 500)
                    for value in session.scalars(
                        select(func.max(event.sequence)).where(
                            event.operation_id.in_(group),
                            event.transaction_kind == "file_apply",
                            committed,
                        )
                    )
                ),
                default=0,
            )
            following = session.scalars(
                select(event.operation_id)
                .where(event.sequence > last, event.transaction_kind == "file_apply", committed)
                .order_by(event.sequence)
                .limit(_ONE_TRANSACTION)
            )
            return [str(operation) for operation in following]

    def _shared_playlist_edits(
        self, operation_ids: list[str]
    ) -> tuple[tuple[str, PlaylistEdit], ...]:
        """The shared playlist edits of the committed file writes among ``operation_ids``."""

        edits: list[tuple[str, PlaylistEdit]] = []
        with self._session_factory() as session:
            for operation_id in operation_ids:
                document = session.scalar(
                    select(FileTransactionEventModel.payload_document).where(
                        FileTransactionEventModel.operation_id == operation_id,
                        FileTransactionEventModel.transaction_kind == "file_apply",
                        FileTransactionEventModel.event_type.in_(
                            ("COMMITTED", "RECOVERED_COMMITTED")
                        ),
                    )
                )
                if document is None:
                    continue
                manifest = deserialize_mutation_manifest(json.loads(document)["manifest_document"])
                edits.extend(
                    (operation_id, item) for item in manifest.playlist_edits if item.shared
                )
        return tuple(edits)

    def load_settings(self) -> UserSettings:
        """The saved user settings (0.7.54: ``journal_tag_before_state``)."""

        from beatneat.db.settings_repository import UserSettingsRepository

        with self._session_factory() as session:
            return UserSettingsRepository(session).load()

    def require_apply_authority(self, payload: dict[str, object]) -> None:
        """Fail unless an Apply payload has exact durable Review authority."""

        document = _encode_payload(payload, "file_apply")
        with self._session_factory() as session:
            _require_durable_review_authority(session, document)

    def review_authority_problems(
        self,
        members: list[tuple[MutationManifest, str, bool]],
        *,
        require_snapshot: bool = True,
    ) -> dict[int, str]:
        """Each member (manifest, review candidate, source removal authorized) an Apply's
        durable Review authority would refuse, with the plain reason (0.8.62; nothing writes).

        A Bulk Apply asks before it starts, so a refused file no longer stops the batch part-way
        (production 2026-11-29: the third of 32 files, after two were written and put back).
        Review's preview asks without ``require_snapshot`` (the snapshot is bound at the
        confirmation). A member whose decision a live or committed Apply already consumed is
        left to that Apply's own resume rules (``MetadataMutationExecutor.apply``).
        """

        problems: dict[int, str] = {}
        with self._session_factory() as session:
            ids = [manifest.decision_id for manifest, _, _ in members]
            # Use the indexed journal to rule out untouched approvals together. For a
            # hit, retain the usual distinction between live and compensated Applies.
            touched = set(
                session.scalars(
                    text(
                        f"SELECT DISTINCT {APPLY_DECISION_COLUMN} FROM file_transaction_events "  # nosec B608
                        f"INDEXED BY {APPLY_DECISION_INDEX} WHERE transaction_kind = 'file_apply' "
                        f"AND {APPLY_DECISION_COLUMN} IN (SELECT value FROM json_each(:ids))"
                    ),
                    {"ids": json.dumps(ids)},
                )
            )
            consumed = {
                index
                for index, decision in enumerate(ids)
                if decision in touched
                and self.latest_blocking_apply_for_decision(decision) is not None
            }
            approvals = {
                row.id: row
                for batch in batched(ids, 500)
                for row in session.scalars(
                    select(ReviewDecisionModel).where(ReviewDecisionModel.id.in_(batch))
                )
            }
            for index, (manifest, candidate_id, removal) in enumerate(members):
                if index in consumed:
                    continue
                problem = review_authority_problem(
                    session,
                    manifest,
                    review_candidate_id=candidate_id,
                    source_removal_authorized=removal,
                    manifest_document=serialize_mutation_manifest(manifest),
                    require_snapshot=require_snapshot,
                    approvals=approvals,
                )
                if problem is not None:
                    problems[index] = problem
        return problems

    def append(
        self,
        *,
        operation_id: str,
        transaction_kind: FileTransactionKind,
        event_type: FileEventType,
        payload: dict[str, object],
        parent_operation_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> FileTransactionEvent:
        with self._session_factory.begin() as session:
            return self.append_in_session(
                session,
                operation_id=operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                payload=payload,
                parent_operation_id=parent_operation_id,
                occurred_at=occurred_at,
            )

    def append_in_session(
        self,
        session: Session,
        *,
        operation_id: str,
        transaction_kind: FileTransactionKind,
        event_type: FileEventType,
        payload: dict[str, object],
        parent_operation_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> FileTransactionEvent:
        """Append using a caller-owned SQL transaction for atomic projection updates."""

        _validate_operation_id(operation_id)
        if parent_operation_id is not None:
            _validate_operation_id(parent_operation_id)
        document = _encode_payload(payload, transaction_kind)
        timestamp = (occurred_at or datetime.now(UTC)).astimezone(UTC)
        models = tuple(
            session.scalars(
                select(FileTransactionEventModel)
                .where(FileTransactionEventModel.operation_id == operation_id)
                .order_by(FileTransactionEventModel.event_index.asc())
            )
        )
        previous = models[-1] if models else None
        previous_type = None if previous is None else previous.event_type
        if event_type not in _ALLOWED.get(previous_type, frozenset()):
            raise ValueError(
                f"Illegal file transaction transition: {previous_type!r} -> {event_type!r}."
            )
        if previous is not None and (
            previous.transaction_kind != transaction_kind
            or previous.parent_operation_id != parent_operation_id
        ):
            raise ValueError("Transaction identity fields cannot change between events.")
        if previous is None:
            if transaction_kind == "file_apply" and parent_operation_id is not None:
                raise ValueError("File Apply transactions cannot have a parent operation.")
            if transaction_kind == "file_undo":
                if parent_operation_id is None:
                    raise ValueError("File Undo transactions require a parent Apply operation.")
                parent_models = tuple(
                    session.scalars(
                        select(FileTransactionEventModel)
                        .where(FileTransactionEventModel.operation_id == parent_operation_id)
                        .order_by(FileTransactionEventModel.event_index.asc())
                    )
                )
                if (
                    not parent_models
                    or parent_models[-1].transaction_kind != "file_apply"
                    or parent_models[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
                ):
                    raise ValueError("File Undo parent must be a committed Apply transaction.")
                validate_file_undo_parent(
                    operation_id, document, parent_models[-1].payload_document
                )
                undo_models = tuple(
                    session.scalars(
                        select(FileTransactionEventModel).where(
                            FileTransactionEventModel.transaction_kind == "file_undo",
                            FileTransactionEventModel.parent_operation_id == parent_operation_id,
                        )
                    )
                )
                latest_undo = {model.operation_id: model for model in undo_models}.values()
                if any(
                    model.event_type not in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
                    for model in latest_undo
                ):
                    raise ValueError("File Apply already has an active or completed Undo.")
            if transaction_kind == "file_apply":
                _require_inbox_permission(session, payload)
                _require_durable_review_authority(session, document)
        model = FileTransactionEventModel(
            operation_id=operation_id,
            event_index=len(models) + 1,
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

    def load_transaction(self, operation_id: str) -> tuple[FileTransactionEvent, ...]:
        _validate_operation_id(operation_id)
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FileTransactionEventModel)
                    .where(FileTransactionEventModel.operation_id == operation_id)
                    .order_by(FileTransactionEventModel.event_index.asc())
                )
            )
        return tuple(_event(model) for model in models)

    def undo_heads(self, parent_operation_id: str) -> tuple[FileTransactionEvent, ...]:
        """The latest event of every Undo of one Apply, oldest Undo first (0.8.65).

        Read through the parent index (``ix_file_event_undo_parent``): an Apply has at most a
        handful of Undo attempts, so this never grows with the library.
        """

        _validate_operation_id(parent_operation_id)
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FileTransactionEventModel)
                    .where(
                        FileTransactionEventModel.transaction_kind == "file_undo",
                        FileTransactionEventModel.parent_operation_id == parent_operation_id,
                    )
                    .order_by(FileTransactionEventModel.sequence.asc())
                )
            )
        latest = {model.operation_id: model for model in models}
        return tuple(_event(model) for model in latest.values())

    def apply_sources_started_between(
        self, start: datetime, end: datetime, *, limit: int = 5000
    ) -> dict[str, str]:
        """Each file Apply whose intent was recorded in a time window: its operation id and
        the path its file had before the write (0.8.65), oldest first.

        Read through the time index (``ix_file_event_occurred_sequence``): the work grows
        with the writes inside the window, never with the journal or the library.
        """

        if isinstance(limit, bool) or not 1 <= limit <= 5000:
            raise ValueError("A window of file Applies returns 1-5,000 operations.")
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FileTransactionEventModel)
                    .where(
                        FileTransactionEventModel.occurred_at >= start.astimezone(UTC),
                        FileTransactionEventModel.occurred_at <= end.astimezone(UTC),
                        FileTransactionEventModel.transaction_kind == "file_apply",
                        FileTransactionEventModel.event_type == "INTENT_RECORDED",
                    )
                    .order_by(FileTransactionEventModel.sequence.asc())
                    .limit(limit)
                )
            )
        sources: dict[str, str] = {}
        for model in models:
            source = _event(model).payload.get("source")
            if isinstance(source, str) and source:
                sources[model.operation_id] = source
        return sources

    def list_recent(
        self,
        *,
        limit: int = 100,
        sort_column: int = 1,
        descending: bool = True,
    ) -> tuple[FileTransactionEvent, ...]:
        if limit < 1 or limit > 1000:
            raise ValueError("Recent event limit must be between 1 and 1000.")
        sort_expressions = (
            FileTransactionEventModel.event_type,
            FileTransactionEventModel.occurred_at,
            func.json_extract(FileTransactionEventModel.payload_document, "$.source"),
            func.json_extract(FileTransactionEventModel.payload_document, "$.target"),
            FileTransactionEventModel.transaction_kind,
            FileTransactionEventModel.operation_id,
            FileTransactionEventModel.parent_operation_id,
        )
        if isinstance(sort_column, bool) or not 0 <= sort_column < len(sort_expressions):
            raise ValueError("File transaction sort column is invalid.")
        primary = sort_expressions[sort_column]
        ordered = primary.desc() if descending else primary.asc()
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FileTransactionEventModel)
                    .order_by(ordered, FileTransactionEventModel.sequence.desc())
                    .limit(limit)
                )
            )
        return tuple(_event(model) for model in models)

    def list_incomplete(
        self, *, limit: int = 100, after_sequence: int = 0
    ) -> tuple[FileTransactionEvent, ...]:
        """Return the latest nonterminal event for each bounded interrupted operation."""

        if limit < 1 or limit > 1000:
            raise ValueError("Incomplete event limit must be between 1 and 1000.")
        opened = PendingFileRecoveryModel
        latest_sequences = select(opened.event_sequence).where(
            opened.family == "file", opened.volume == ""
        )
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FileTransactionEventModel)
                    .where(
                        FileTransactionEventModel.sequence.in_(latest_sequences),
                        FileTransactionEventModel.sequence > after_sequence,
                        FileTransactionEventModel.event_type.not_in(_TERMINAL_EVENTS),
                    )
                    .order_by(FileTransactionEventModel.sequence.asc())
                    .limit(limit)
                )
            )
        return tuple(_event(model) for model in models)

    def stopped_undos(self) -> Iterator[FileTransactionEvent]:
        """Include old failures closed since the song returned. Never scan successful Undos."""
        model = FileTransactionEventModel
        stopped = select(model.operation_id).where(
            model.transaction_kind == "file_undo",
            model.event_type.in_(
                ("ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED", "RECOVERY_REQUIRED")
            ),
        )
        heads = (
            select(func.max(model.sequence))
            .where(model.operation_id.in_(stopped))
            .group_by(model.operation_id)
        )
        query = (
            select(model)
            .where(
                model.sequence.in_(heads),
                model.event_type.in_(
                    (
                        "ABORTED",
                        "ROLLED_BACK",
                        "RECOVERED_NOT_PROMOTED",
                        "FILESYSTEM_COMMITTED",
                        "PROJECTION_INTENT",
                        "PROJECTION_UPDATED",
                        "COMMITTED",
                        "RECOVERED_COMMITTED",
                    )
                ),
            )
            .order_by(model.sequence.desc())
            .limit(128)
        )
        page = query
        while True:
            with self._session_factory() as session:
                events = tuple(_event(row) for row in session.scalars(page))
            yield from events
            if len(events) < 128:
                return
            page = query.where(model.sequence < events[-1].sequence)

    def aborted_apply_ids(self, *, limit: int = 1000) -> tuple[str, ...]:
        """The operations of the most recent ``ABORTED`` Applies, newest first (0.8.65).

        Through the event type index (``ix_file_event_type_sequence``): only the refused
        Applies' own rows are read.
        """

        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Aborted Apply limit must be between 1 and 1000.")
        with self._session_factory() as session:
            return tuple(
                session.scalars(
                    select(FileTransactionEventModel.operation_id)
                    .where(
                        FileTransactionEventModel.event_type == "ABORTED",
                        FileTransactionEventModel.transaction_kind == "file_apply",
                    )
                    .order_by(FileTransactionEventModel.sequence.desc())
                    .limit(limit)
                )
            )

    def list_attention(self, *, limit: int = 1000) -> tuple[FileTransactionEvent, ...]:
        """Return each operation whose latest state still needs recovery or projection."""

        if isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("Attention event limit must be between 1 and 1000.")
        with self._session_factory() as session:
            models = tuple(
                session.scalars(
                    select(FileTransactionEventModel).from_statement(
                        attention_heads(FileTransactionEventModel)
                    ),
                    {"limit": limit},
                )
            )
        return tuple(_event(model) for model in models)

    def committed_writes_from(self, size_bytes: int, sha256: str) -> tuple[ByteEvent, ...]:
        """Committed, not undone writes of any file that started from exactly these bytes.

        Metadata writes, cover writes and truncated-frame repairs, oldest first, through the
        indexed ``WrittenTwinRepository.events_from`` (0.7.51: the superseded-Apply rule).
        Read-only.
        """

        with self._session_factory() as session:
            return WrittenTwinRepository(session).events_from(size_bytes, sha256)

    def latest_undoable_apply(self) -> FileTransactionEvent | None:
        # 0.7.74: only the chosen event is loaded whole. 0.8.33: the rule is read from the
        # newest event back, stopping at the answer (``undo_eligibility``'s
        # ``newest_undoable_sequence``); five columns of every event (1.29 million on
        # production) took minutes of Python at each desktop start.
        model = FileTransactionEventModel
        with self._session_factory() as session:
            sequence = HomeOverviewRepository(session).undoable_sequence("file")
            if sequence is None:
                return None
            chosen = session.get(model, sequence)
        return None if chosen is None else _event(chosen)

    def latest_blocking_apply_for_decision(self, decision_id: str) -> FileTransactionEvent | None:
        """Return the newest live or committed Apply that consumed one decision.

        Safely compensated attempts do not consume the durable Review authority and
        are intentionally excluded so the exact operation can be retried.
        """

        blocking = tuple(
            model
            for model in self._apply_heads(decision_id)
            if model.event_type not in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
        )
        return None if not blocking else _event(max(blocking, key=lambda model: model.sequence))

    def latest_apply_for_decision(self, decision_id: str) -> FileTransactionEvent | None:
        """The newest Apply of one decision, also one that changed nothing in the end (0.9.10)."""

        heads = self._apply_heads(decision_id)
        return _event(max(heads, key=lambda model: model.sequence)) if heads else None

    def _apply_heads(self, decision_id: str) -> tuple[FileTransactionEventModel, ...]:
        """The last event of each Apply of one decision."""

        if not decision_id or len(decision_id) > 200 or decision_id != decision_id.strip():
            raise ValueError("Review decision identity is invalid.")
        with self._session_factory() as session:
            # 0.7.57: through an index (reading every payload took 1.37 s a file on a large
            # journal). 0.8.36 (part JX): the decision's events from ix_file_event_apply_decision_id
            # alone (named, so no statistics can plan it as a walk of the journal), then each by
            # its key; the union with the JSON expression of 0064 read every compressed payload's
            # NULL text and, with fresh statistics, scanned the journal.
            sequences = [
                int(sequence)
                for (sequence,) in session.execute(
                    text(_DECISION_EVENTS_SQL), {"decision_id": decision_id}
                )
            ]
            models = tuple(
                sorted(
                    session.scalars(
                        select(FileTransactionEventModel).where(
                            FileTransactionEventModel.sequence.in_(sequences)
                        )
                    ),
                    key=lambda model: model.sequence,
                )
                if sequences
                else ()
            )
        return tuple({model.operation_id: model for model in models}.values())


def _event(model: FileTransactionEventModel) -> FileTransactionEvent:
    payload = json.loads(model.payload_document)
    if not isinstance(payload, dict):
        raise ValueError("File transaction payload is not an object.")
    return FileTransactionEvent(
        sequence=model.sequence,
        operation_id=model.operation_id,
        event_index=model.event_index,
        parent_operation_id=model.parent_operation_id,
        transaction_kind=cast(FileTransactionKind, model.transaction_kind),
        event_type=cast(FileEventType, model.event_type),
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


def _encode_payload(payload: object, transaction_kind: object) -> str:
    if not isinstance(payload, dict):
        raise ValueError("File transaction payload must be a JSON object.")
    try:
        document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except (TypeError, ValueError) as exc:
        raise ValueError("File transaction payload must contain only JSON values.") from exc
    if len(document) < 2 or len(document) > MAXIMUM_PAYLOAD_CHARACTERS or "\x00" in document:
        raise ValueError("File transaction payload must be bounded and NUL-free.")
    validate_file_transaction_payload(document, transaction_kind)
    return document


def validate_file_transaction_payload(document: object, transaction_kind: object) -> None:
    """Reject payloads whose outer transaction identity diverges from its manifest."""

    if not isinstance(document, str) or not document or len(document) > MAXIMUM_PAYLOAD_CHARACTERS:
        raise ValueError("File transaction payload must be bounded JSON text.")
    try:
        payload = json.loads(document)
    except json.JSONDecodeError as exc:
        raise ValueError("File transaction payload must be valid JSON.") from exc
    required = {
        "manifest_document",
        "review_candidate_id",
        "apply_authorized",
        "source_removal_authorized",
        "source",
        "target",
        "backup",
        "staged",
        "before",
    }
    if transaction_kind not in {"file_apply", "file_undo"}:
        raise ValueError("File transaction kind is invalid.")
    if (
        not isinstance(payload, dict)
        or not required.issubset(payload)
        or not set(payload)
        <= (
            required
            | {
                "after",
                "filesystem_committed_at",
                "undo_safety",
                "recovery_resolution",
                "superseded_by_current_inventory",
                "superseded_by_recovery_operation_id",
                # 0.7.51: a never-promoted Apply superseded by a later committed write of its
                # file, and the staged copy recovery set aside for an interrupted Apply.
                "superseded_by_file_operation_id",
                "superseded_by_chain",
                # 0.8.61: what superseded an Apply past its intent (a tag or cover write, a
                # repair), and the facts the user checked before marking an entry resolved
                # (``db/recovery_resolution_fields``).
                "superseded_by_kind",
                RESOLUTION_FACTS_KEY,
                INTERRUPTED_STAGE_KEY,
                TAG_BEFORE_STATE_KEY,
                # 0.7.60: what a failed Apply's step met (``application/failure_detail``).
                FAILURE_KEY,
                # 0.8.64 (bus 0120): the tag fields the write sets, for media servers
                # (``application/media_fields_set``).
                MEDIA_FIELDS_SET_KEY,
                # 0.8.65: a moved file's original was recorded as removed while its delete
                # was still pending on the storage (``application/removal_settling``).
                SOURCE_REMOVAL_KEY,
                # 0.9.10: the playlists that this Undo left as something else saved them, and
                # what was measured of the song's sound before the write.
                PLAYLISTS_LEFT,
                PRIOR_EVIDENCE,
            }
        )
    ):
        raise ValueError("File transaction payload has unexpected fields.")
    if payload.get(SOURCE_REMOVAL_KEY, DELETE_PENDING) != DELETE_PENDING:
        raise ValueError("File transaction payload has an unknown source removal note.")
    if PLAYLISTS_LEFT in payload and transaction_kind != "file_undo":
        raise ValueError("Only an Undo leaves a playlist as it is.")
    if FAILURE_KEY in payload:
        validate_failure_document(payload[FAILURE_KEY])
    if MEDIA_FIELDS_SET_KEY in payload:
        from beatneat.application.media_fields_set import from_document

        if from_document(payload[MEDIA_FIELDS_SET_KEY]) is None:
            raise ValueError("File transaction payload names invalid media fields.")
    _validate_recovery_fields(payload)
    if TAG_BEFORE_STATE_KEY in payload:
        from beatneat.audio.tag_preservation import validate_before_state_document

        validate_before_state_document(payload[TAG_BEFORE_STATE_KEY])
    manifest = deserialize_mutation_manifest(payload["manifest_document"])
    _validate_playlist_evidence(payload, manifest, undo=transaction_kind == "file_undo")
    if not {each.path for each in playlists_left_from(payload.get(PLAYLISTS_LEFT))} <= {
        edit.path for edit in manifest.playlist_edits
    }:
        raise ValueError("File transaction payload names a playlist outside its plan.")
    expected_before = asdict(manifest.source)
    expected_before["path"] = str(manifest.source.path)
    if (
        not isinstance(payload["review_candidate_id"], str)
        or not payload["review_candidate_id"].strip()
        or payload["apply_authorized"] is not True
        or payload["source_removal_authorized"] is not manifest.requires_source_removal
    ):
        raise ValueError("File transaction payload does not match its canonical manifest.")
    if transaction_kind == "file_apply" and (
        payload["source"] != str(manifest.source.path)
        or payload["target"] != str(manifest.target_path)
        or payload["backup"] != str(manifest.backup_path)
        or payload["staged"] != str(manifest.staging_path)
        or payload["before"] != expected_before
    ):
        raise ValueError("File Apply payload does not match its canonical manifest.")


def _validate_playlist_evidence(
    payload: dict[str, object], manifest: MutationManifest, *, undo: bool
) -> None:
    from beatneat.application.playlist_file_transactions import (
        PLAYLIST_SWAP_EVIDENCE,
        playlist_swaps_from_evidence,
    )

    for field in ("before", "after"):
        identity = payload.get(field)
        if not isinstance(identity, dict):
            continue
        if manifest.playlist_edits and (field == "after" or undo):
            playlist_swaps_from_evidence(
                manifest.playlist_edits,
                identity.get(PLAYLIST_SWAP_EVIDENCE),
                undo=undo and field == "after",
                own_lines=True,
            )
        elif PLAYLIST_SWAP_EVIDENCE in identity:
            raise ValueError("Playlist evidence requires a matching exact Apply plan.")


def _validate_recovery_fields(payload: dict[str, object]) -> None:
    """The shapes of the 0.7.51 recovery fields (an operation id, ids, a disposal record)."""

    superseding = payload.get("superseded_by_file_operation_id")
    if superseding is not None:
        _validate_operation_id(superseding)
    chain = payload.get("superseded_by_chain")
    if chain is not None and (
        not isinstance(chain, list)
        or len(chain) > 64
        or any(not isinstance(item, str) or not 1 <= len(item) <= 64 for item in chain)
    ):
        raise ValueError("File transaction superseding chain is malformed.")
    kind = payload.get("superseded_by_kind")
    if kind is not None and kind not in SUPERSEDING_KINDS:
        raise ValueError("File transaction superseding kind is invalid.")
    if (superseding is not None or chain is not None or kind is not None) and payload.get(
        "recovery_resolution"
    ) != "superseded":
        raise ValueError("A superseding write is recorded only with a superseded resolution.")
    # 0.8.61: a resolution is one of the known ones; a marked one names the facts checked.
    resolution = payload.get("recovery_resolution")
    if resolution is not None and resolution not in FILE_RESOLUTIONS:
        raise ValueError("File transaction recovery resolution is invalid.")
    facts = payload.get(RESOLUTION_FACTS_KEY)
    if facts is not None:
        validate_resolution_facts(facts)
    if (facts is not None) != (resolution == MARKED_RESOLVED):
        raise ValueError("A marked resolution records exactly the facts the user checked.")
    stage = payload.get(INTERRUPTED_STAGE_KEY)
    if stage is not None:
        InterruptedStageDisposal.from_document(stage)


def _require_inbox_permission(session: Session, payload: Mapping[str, object]) -> None:
    """The permission of the Inbox folder, for exactly this song, in the write's transaction.

    A song that the Inbox decided is never written without one: not by a worker thread that wasn't
    handed the permission, and not by any other tool that gets hold of the decision.
    """
    from beatneat.application.inbox_rules import (
        PermissionRefusedError,
        check_running_permission,
    )
    from beatneat.application.standing_permission import running_grant
    from beatneat.domain.inbox import InboxGrant

    check_running_permission(session, (Path(str(payload["source"])),))
    if not isinstance(running_grant(), InboxGrant):
        manifest = deserialize_mutation_manifest(str(payload["manifest_document"]))
        provider = session.scalar(
            select(ReviewDecisionModel.provider).where(
                ReviewDecisionModel.id == manifest.decision_id
            )
        )
        if provider == INBOX_WRITE_PROVIDER:
            from beatneat.ui.messages_inbox_run import INBOX_RUN_PERMISSION

            raise PermissionRefusedError(INBOX_RUN_PERMISSION())


def _require_durable_review_authority(session: Session, document: str) -> None:
    payload = json.loads(document)
    manifest = deserialize_mutation_manifest(payload["manifest_document"])
    problem = review_authority_problem(
        session,
        manifest,
        review_candidate_id=payload["review_candidate_id"],
        source_removal_authorized=payload["source_removal_authorized"],
        manifest_document=payload["manifest_document"],
    )
    if problem is not None:
        raise ReviewAuthorityError(problem)


# The decision values a file Apply writes exactly: (the plain name, the decision's column, the
# manifest's managed value).
_AUTHORITY_VALUES: tuple[tuple[str, str, str], ...] = (
    ("title", "proposed_title", "title"),
    ("artist", "proposed_artist", "artist"),
    ("album", "proposed_album", "album"),
    ("date", "proposed_date", "date"),
    ("genre", "proposed_genre", "genre"),
    ("composer", "proposed_composer", "composer"),
    ("producer", "proposed_producer", "producer"),
    ("publisher", "proposed_publisher", "publisher"),
    ("lyrics", "proposed_lyrics", "lyrics"),
)


def review_authority_problem(
    session: Session,
    manifest: MutationManifest,
    *,
    review_candidate_id: object,
    source_removal_authorized: object,
    manifest_document: object,
    require_snapshot: bool = True,
    approvals: dict[str, ReviewDecisionModel] | None = None,
) -> str | None:
    """Why a file Apply lacks its exact durable Review authority, in plain words, or None.

    The rule every file Apply's first journal event is held to: an approved decision for this
    file and candidate whose values are exactly the manifest's, and (``require_snapshot``) the
    immutable execution snapshot the confirmation bound. 0.8.62: the first difference is named
    ("its approval writes no genre, but this Apply would write "BadMusic""); lyrics are never
    quoted.
    """

    decision = (
        approvals.get(manifest.decision_id)
        if approvals is not None
        else session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == manifest.decision_id)
        )
    )
    if decision is None:
        return "its approval no longer exists"
    if decision.decision != "approved":
        return "it is no longer approved"
    from beatneat.db.review_execution_repository import inbox_decision_matches

    if decision.candidate_id != review_candidate_id or not inbox_decision_matches(
        decision, manifest
    ):
        return "its approval is now for another proposal"
    if decision.path != str(manifest.source.path):
        return "its approval is for the file at another path"
    for name, column, field in _AUTHORITY_VALUES:
        approved = getattr(decision, column)
        written = getattr(manifest.managed_values, field)
        if approved != written:
            if name == "lyrics":
                return "its approved lyrics differ from the lyrics this Apply would write"
            return (
                f"its approval writes {_value_words(approved, name)}, but this Apply would write "
                f"{_value_words(written, name)}"
            )
    if not require_snapshot:
        return None
    snapshot = session.get(ReviewExecutionSnapshotModel, manifest.manifest_id)
    if snapshot is None:
        return "the confirmed snapshot of its change is missing"
    if (
        snapshot.decision_id != manifest.decision_id
        or snapshot.candidate_id != review_candidate_id
        or snapshot.source_path != str(manifest.source.path)
        or snapshot.manifest_document != manifest_document
        or snapshot.apply_authorized is not True
        or snapshot.source_removal_authorized is not source_removal_authorized
    ):
        return "the confirmed snapshot of its change differs from this Apply"
    return None


def _value_words(value: object, name: str) -> str:
    """``"Rock"`` as the genre; ``no genre`` for an empty value."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return f"no {name}"
    text_value = " ".join(str(value).split())
    if len(text_value) > 80:
        text_value = text_value[:79].rstrip() + "\N{HORIZONTAL ELLIPSIS}"
    return f'"{text_value}" as the {name}'


def validate_file_undo_parent(
    operation_id: object, document: object, parent_document: object
) -> None:
    """Require an initial Undo payload to derive exactly from its Apply parent."""

    _validate_operation_id(operation_id)
    if not isinstance(document, str) or not isinstance(parent_document, str):
        raise ValueError("File Undo payload or durable Apply parent is invalid.")
    payload = json.loads(document)
    parent = json.loads(parent_document)
    if not isinstance(payload, dict) or not isinstance(parent, dict):
        raise ValueError("File Undo payload or durable Apply parent is invalid.")
    for key in (
        "manifest_document",
        "review_candidate_id",
        "apply_authorized",
        "source_removal_authorized",
        "source",
        "target",
        "backup",
    ):
        if payload.get(key) != parent.get(key):
            raise ValueError("File Undo does not match its durable Apply parent.")
    if payload.get("before") != parent.get("after"):
        raise ValueError("File Undo source identity does not match its durable Apply parent.")
    if "after" in payload:
        raise ValueError("File Undo does not match its durable Apply parent.")
    source = Path(str(payload.get("source")))
    backup = Path(str(payload.get("backup")))
    manifest = deserialize_mutation_manifest(str(payload.get("manifest_document")))
    suffix = ".mp3" if manifest.schema_version in {2, 3} else source.suffix
    # 0.7.60: the bounded name, or the pre-0.7.60 one an earlier release journaled.
    expected_staged = {
        str(path) for path in undo_staging_paths(source, cast(str, operation_id), suffix)
    }
    expected_safety = tuple(
        str(path) for path in undo_safety_paths(backup, cast(str, operation_id), suffix)
    )
    if (
        payload.get("staged") not in expected_staged
        or payload.get("undo_safety") not in expected_safety
    ):
        raise ValueError("File Undo does not match its durable Apply parent.")
