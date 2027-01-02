"""Read-only facts the Activity workspace groups into rows (0.8.9, Activity and Tools).

Activity shows one row per thing the user did. The journals record each thing as many events (a
Review Apply of three tracks is 27 file events, 5 batch events and three decisions), so the
application (``application/activity_feed.py``) folds them; this module only reads, bounded and
indexed:

* each file write's facts from its terminal event (``COMMITTED``): its source and target paths,
  the decision that authorized it (the manifest's ``decision_id``) and the title, artist and
  album it wrote, so a row can name its tracks, its source (Review, Full Auto, a tool) and be
  searched;
* the decisions' provider and origin, and the newest Review decisions themselves;
* which approvals are still waiting (not applied, not superseded), so Activity can offer Revoke;
* a transaction's journal steps (every event of its operations), for the row's journal fold;
* 0.8.37 (part LE): a write's ``PREPARED`` payload (the values written and the tags before), so
  a row's details say what each write replaced.

Every query names its operations or a limit; nothing here writes. A query that names its
operations filters the event type without an index (``_by_operation``): with the type as
an index term SQLite walked every terminal event of the journal for each chunk of 400
operations (20 s for 21,000 writes on a production database) instead of each operation's
few events.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import ColumnElement, case, func, literal, or_, select, text
from sqlalchemy.orm import Session, aliased

from beatneat.application.playlists_left import (
    PLAYLISTS_LEFT,
    PlaylistLeft,
    playlists_left_from,
    worth_naming,
)
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.duplicate_recovery_repository import payload_path
from beatneat.db.filename_rename_repository import REPORT
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    BulkFileTransactionEventModel,
    DuplicateRecoveryEventModel,
    FilenameRecoveryEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.recovery_resolution_fields import is_closed
from beatneat.domain.release_identity import canonical_uuid

# A batch's members' committed events in a range of the journal (``_member_range``): every fact
# (with the manifest's decision and written values), or only the source and target paths.
_MEMBER_RANGE: Final = (
    "FROM file_transaction_events "
    "WHERE event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') AND sequence BETWEEN ? AND ?"
)
# The payload itself, read here: a payload is canonical JSON (``_encode_payload``: sorted keys, no
# spaces, ASCII), so its top-level strings are found and decoded alone (``_payload_string``),
# far cheaper than parsing the payload and its manifest whole, in SQLite or in Python.
# 0.8.x (unreleased; part Z): a payload is text or compressed (migration 0091).
_MEMBER_PAYLOADS_SQL: Final = f"SELECT operation_id, {journal_document_sql()} {_MEMBER_RANGE}"
StepJournal = Literal[
    "file",
    "bulk",
    "artwork",
    "filename",
    "recovery",
    "plex_nfo",
    "artist_image",
    "album_cover_file",
    "sidecar_settlement",
]
# Bound every IN list (SQLite's default host-parameter limit is far higher; this keeps each
# statement small and its plan an index walk).
_CHUNK: Final = 400
MAX_DECISIONS: Final = 5000
# The decision a file Apply consumed, in its indexed column (``ix_file_event_apply_decision_id``,
# migration 0091), as ``file_transaction_repository.APPLY_DECISION_COLUMN`` reads it. 0.8.36
# (part JX, migration 0096): every event has it, so it is the only lookup (the JSON expression
# index of 0064 held NULL for every compressed payload and was dropped).
APPLY_DECISION_COLUMN: Final = "manifest_decision_id"
_APPLY_DECISION_INDEX: Final = "ix_file_event_apply_decision_id"
_TERMINAL_FILE_EVENTS: Final = ("COMMITTED", "RECOVERED_COMMITTED")
_STEP_MODELS: Final[dict[str, Any]] = {
    "file": FileTransactionEventModel,
    "bulk": BulkFileTransactionEventModel,
    "artwork": ArtworkTransactionEventModel,
    "filename": FilenameRenameEventModel,
    "recovery": DuplicateRecoveryEventModel,
}


@dataclass(frozen=True, slots=True)
class InterruptedReview:
    run_id: str
    operation: str
    submitted_at: str
    finished_at: str
    lost_writer: bool
    before_write: bool


@dataclass(frozen=True, slots=True)
class StoppedReviewBatch:
    operation_id: str
    occurred_at: datetime
    message: str
    settled: bool
    # 0.9.9: whether it kept the files it wrote on purpose. One that didn't is listed only while
    # it is open: its songs may wait for the playlist it never updated.
    kept_written: bool = True


@dataclass(frozen=True, slots=True)
class FileWriteFacts:
    """What one committed file write did, from its terminal event."""

    operation_id: str
    source: str | None
    target: str | None
    decision_id: str | None
    title: str | None
    artist: str | None
    album: str | None
    letter_repair: bool = False


@dataclass(frozen=True, slots=True)
class DecisionFacts:
    """Where a decision came from."""

    decision_id: str
    provider: str
    origin: str


@dataclass(frozen=True, slots=True)
class DecisionRow:
    """One immutable Review decision, as Activity lists it."""

    sequence: int
    decision_id: str
    batch_id: str
    inventory_record_id: int
    path: str
    decision: str
    provider: str
    origin: str
    title: str
    artist: str
    album: str | None
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class JournalStep:
    """One event of a transaction: a verified step of its journal."""

    journal: StepJournal
    operation_id: str
    event_index: int
    event_type: str
    occurred_at: datetime
    recovery_kind: str = ""
    source_path: str = ""
    parent: str = ""
    cover: dict[str, str] | None = None


def _cover_step(journal: str, model: Any) -> Any:
    # Extract only on the details request and on one step per operation. An MP3 may
    # have had its tags and picture committed in one transaction.
    if journal == "artwork":
        return case(
            (
                model.event_index == 1,
                func.json_extract(model.payload_document, "$.artwork_provenance"),
            )
        )
    if journal == "file":
        return case(
            (
                model.event_type == "PREPARED",
                func.json_extract(
                    func.json_extract(model.payload_document, "$.manifest_document"),
                    "$.artwork.provenance",
                ),
            )
        )
    return None


def _cover_facts(document: str | None) -> dict[str, str] | None:
    if not document:
        return None
    facts = json.loads(document)
    names = ("release_id", "selection_reason", "payload_sha256")
    if isinstance(facts, dict) and all(isinstance(facts.get(key), str) for key in names):
        return {name: facts[name] for name in names}
    return None


def _kept_written(payload: dict[str, object]) -> bool:
    stopped = payload.get("stopped")
    return isinstance(stopped, dict) and stopped.get("mode") == "keep_written"


class ActivityRepository:
    """Bounded read-only queries behind the Activity rows."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def interrupted_review(self, *, limit: int) -> tuple[InterruptedReview, ...]:
        """The write boundary precedes even the first file intent. Only a positive marker
        proves the write never started. An absent marker proves neither outcome."""
        rows = self._session.execute(
            text(
                "SELECT run_id, operation, submitted_at, finished_at, stop_reason, "
                "json_type(progress_document, '$.review_before_write') AS before_write FROM ("
                "SELECT run_id, operation, submitted_at, finished_at, stop_reason, "
                "transport, progress_document FROM operation_runs WHERE status = 'interrupted' "
                "ORDER BY submitted_at DESC LIMIT :limit"
                ") WHERE transport = 'desktop_review' AND finished_at IS NOT NULL"
            ),
            {"limit": limit},
        )
        return tuple(
            InterruptedReview(
                run_id=row.run_id,
                operation=row.operation,
                submitted_at=row.submitted_at,
                finished_at=row.finished_at,
                lost_writer=row.stop_reason == "writer_lease_lost",
                before_write=row.before_write == "true",
            )
            for row in rows
        )

    def stopped_review_batches(self) -> tuple[StoppedReviewBatch, ...]:
        """Read stopped Review batches in the recent recovery journal window."""
        event = BulkFileTransactionEventModel
        newer = aliased(event)
        recent = (
            select(event.operation_id, event.event_index, event.occurred_at, event.payload_document)
            .where(
                event.event_type == "RECOVERY_REQUIRED", event.transaction_kind == "bulk_file_apply"
            )
            .order_by(event.sequence.desc())
            .limit(100)
            .subquery()
        )
        statement = select(
            recent.c.operation_id, recent.c.occurred_at, recent.c.payload_document
        ).where(
            ~select(newer.sequence)
            .where(
                newer.operation_id == recent.c.operation_id,
                newer.event_index > recent.c.event_index,
            )
            .exists(),
            or_(
                func.json_extract(recent.c.payload_document, "$.stopped.mode") == "keep_written",
                func.json_extract(recent.c.payload_document, "$.recovery_resolution").is_(None),
            ),
        )
        return tuple(
            StoppedReviewBatch(
                operation_id=operation_id,
                occurred_at=occurred_at,
                message=str(payload.get("error_message") or "Bulk Apply stopped."),
                settled=is_closed(payload, batch=True),
                kept_written=_kept_written(payload),
            )
            for operation_id, occurred_at, document in self._session.execute(statement)
            if isinstance(payload := json.loads(document), dict)
        )

    def file_write_facts(self, operation_ids: Iterable[str]) -> dict[str, FileWriteFacts]:
        """Each committed file write's paths, decision and written title, artist and album."""

        model = FileTransactionEventModel
        manifest = func.json_extract(model.payload_document, "$.manifest_document")
        facts: dict[str, FileWriteFacts] = {}
        for chunk in _chunks(operation_ids):
            rows = self._session.execute(
                select(model.operation_id, *_fact_columns(model, manifest)).where(
                    model.operation_id.in_(chunk),
                    _by_operation(model.event_type).in_(_TERMINAL_FILE_EVENTS),
                    func.json_valid(manifest),
                )
            )
            for row in rows:
                facts[str(row[0])] = _fact(row)
        return facts

    def written_releases(self, operation_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
        """Only a single explicit release on the committed write identifies an album.

        Never infer membership from a folder, the current inventory or matching titles.
        """
        model = FileTransactionEventModel
        manifest = func.json_extract(model.payload_document, "$.manifest_document")
        ids = "$.managed_values.musicbrainz.album_id"
        releases: dict[str, tuple[str, str]] = {}
        for chunk in _chunks(operation_ids):
            rows = self._session.execute(
                select(
                    model.operation_id,
                    func.json_extract(manifest, ids + "[0]"),
                    func.json_extract(manifest, "$.managed_values.album"),
                ).where(
                    model.operation_id.in_(chunk),
                    model.transaction_kind == "file_apply",
                    _by_operation(model.event_type).in_(_TERMINAL_FILE_EVENTS),
                    func.json_valid(manifest),
                    func.json_array_length(manifest, ids) == 1,
                )
            )
            for operation, value, title in rows:
                release = canonical_uuid(value)
                if release and isinstance(title, str) and title.strip():
                    releases[operation] = release, title.strip()
        return releases

    def restored_review_writes(self, operation_ids: Iterable[str]) -> set[str]:
        """Only a committed Undo puts its exact parent back, even in an older group."""
        model = FileTransactionEventModel
        restored: set[str] = set()
        for chunk in _chunks(operation_ids):
            parents = self._session.scalars(
                select(model.parent_operation_id).where(
                    model.parent_operation_id.in_(chunk),
                    model.transaction_kind == "file_undo",
                    model.event_type.in_(_TERMINAL_FILE_EVENTS),
                )
            )
            restored.update(parent for parent in parents if parent is not None)
        return restored

    def review_backup_paths(self, operation_ids: Iterable[str]) -> dict[str, str]:
        """Backup paths for the visible groups' outstanding writes, by operation."""
        model = FileTransactionEventModel
        paths: dict[str, str] = {}
        for chunk in _chunks(operation_ids):
            rows = self._session.execute(
                select(
                    model.operation_id, func.json_extract(model.payload_document, "$.backup")
                ).where(
                    model.operation_id.in_(chunk),
                    _by_operation(model.event_type).in_(_TERMINAL_FILE_EVENTS),
                    model.transaction_kind == "file_apply",
                )
            )
            paths.update(
                (operation, path) for operation, path in rows if isinstance(path, str) and path
            )
        return paths

    def rename_album_names(self, preview: str) -> dict[str, str]:
        """Only named albums with their own copy receipt in this exact selection."""
        return {
            op: name
            for op, name in self._session.execute(
                text(
                    "SELECT operation_id,json_extract(a.document,'$.name') "
                    "FROM rename_batch_receipts r JOIN rename_batch_albums a "
                    "USING(preview_id,ordinal) WHERE preview_id=:preview AND r.route='copy'"
                ),
                {"preview": preview},
            )
            if isinstance(name, str) and name.strip()
        }

    def rename_documents(self, operations: Sequence[str]) -> dict[str, str]:
        model = FilenameRenameEventModel
        return {
            op: document
            for chunk in _chunks(operations)
            for op, document in self._session.execute(
                select(model.operation_id, model.payload_document).where(
                    model.operation_id.in_(chunk), _by_operation(model.event_type) == "COMMITTED"
                )
            )
        }

    def cover_parents(self, operations: Sequence[str]) -> dict[str, str]:
        """A saved cover's explicit Apply link survives a newer decision or Undo."""
        if not operations:
            return {}
        from beatneat.db.reviewer_decision_repository import reviewer_decisions

        column = reviewer_decisions.c
        embedded = func.json_extract(column.document, "$.embedded_by.operation_id")
        parent = func.json_extract(column.document, "$.embedded_by.apply_operation_id")
        return {
            cover: apply
            for cover, apply in self._session.execute(
                select(embedded, parent).where(
                    column.kind == "cover", embedded.in_(operations), parent.is_not(None)
                )
            )
            if isinstance(cover, str) and isinstance(apply, str)
        }

    def cover_writes(self, operation_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
        """0.9.9: each cover write's song and backup, by operation."""

        model = ArtworkTransactionEventModel
        found: dict[str, tuple[str, str]] = {}
        for chunk in _chunks(operation_ids):
            rows = self._session.execute(
                select(
                    model.operation_id,
                    func.json_extract(model.payload_document, "$.source_path", "$.backup_path"),
                ).where(
                    model.operation_id.in_(chunk),
                    _by_operation(model.event_type).in_(_TERMINAL_FILE_EVENTS),
                    model.transaction_kind == "artwork_apply",
                )
            )
            for operation, document in rows:
                song, backup = json.loads(document)
                if song and backup:
                    found[operation] = song, backup
        return found

    def prepared_payloads(self, operation_ids: Iterable[str]) -> dict[str, str]:
        """Each file write's ``PREPARED`` payload text (0.8.37, part LE): its manifest (the
        values it wrote) and, since 0.7.54, the tags the file had before (``tag_before_state``),
        so Activity can say what each write replaced. One event per operation; bounded by the
        caller (a row's details read at most the tracks they show)."""

        model = FileTransactionEventModel
        payloads: dict[str, str] = {}
        for chunk in _chunks(operation_ids):
            rows = self._session.execute(
                select(model.operation_id, model.payload_document).where(
                    model.operation_id.in_(chunk),
                    _by_operation(model.event_type) == "PREPARED",
                )
            )
            for operation_id, document in rows:
                if isinstance(document, str):
                    payloads[str(operation_id)] = document
        return payloads

    def decision_facts(self, decision_ids: Iterable[str]) -> dict[str, DecisionFacts]:
        """The provider and origin of each decision."""

        model = ReviewDecisionModel
        facts: dict[str, DecisionFacts] = {}
        for chunk in _chunks(decision_ids):
            for decision_id, provider, origin in self._session.execute(
                select(model.id, model.provider, model.origin).where(model.id.in_(chunk))
            ):
                facts[str(decision_id)] = DecisionFacts(
                    str(decision_id), str(provider), str(origin or "manual")
                )
        return facts

    def recent_decisions(self, *, limit: int = 1000) -> tuple[DecisionRow, ...]:
        """The newest ``limit`` Review decisions, newest first."""

        if isinstance(limit, bool) or not 1 <= limit <= MAX_DECISIONS:
            raise ValueError(f"Decision limit must be between 1 and {MAX_DECISIONS}.")
        model = ReviewDecisionModel
        rows = self._session.execute(
            select(
                model.sequence,
                model.id,
                model.batch_id,
                model.inventory_record_id,
                model.path,
                model.decision,
                model.provider,
                model.origin,
                model.proposed_title,
                model.proposed_artist,
                model.proposed_album,
                model.decided_at,
            )
            .order_by(model.sequence.desc())
            .limit(limit)
        )
        return tuple(
            DecisionRow(
                sequence=int(sequence),
                decision_id=str(decision_id),
                batch_id=str(batch_id),
                inventory_record_id=int(record_id),
                path=str(path),
                decision=str(decision),
                provider=str(provider),
                origin=str(origin or "manual"),
                title=str(title),
                artist=str(artist),
                album=_text(album),
                decided_at=_required_time(decided_at),
            )
            for (
                sequence,
                decision_id,
                batch_id,
                record_id,
                path,
                decision,
                provider,
                origin,
                title,
                artist,
                album,
                decided_at,
            ) in rows
        )

    def pending_approvals(self, decisions: Sequence[DecisionRow]) -> frozenset[str]:
        """The decisions among ``decisions`` that are still the approval waiting to be applied.

        A track's approval waits while the track is in the ``approved`` Review state and the
        decision is the track's newest Review decision (a later decision or Apply supersedes
        it). Revoke (``review.unapprove``) withdraws exactly these.
        """

        approved = [row for row in decisions if row.decision == "approved"]
        if not approved:
            return frozenset()
        records = {row.inventory_record_id for row in approved}
        waiting: set[int] = set()
        for chunk in _chunks(str(record) for record in records):
            identifiers = [int(value) for value in chunk]
            waiting.update(
                int(record_id)
                for (record_id,) in self._session.execute(
                    select(InventoryRecordModel.id).where(
                        InventoryRecordModel.id.in_(identifiers),
                        InventoryRecordModel.review_state == "approved",
                    )
                )
            )
        if not waiting:
            return frozenset()
        from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS

        model = ReviewDecisionModel
        newest: dict[int, str] = {}
        for chunk in _chunks(str(record) for record in waiting):
            identifiers = [int(value) for value in chunk]
            latest = (
                select(model.inventory_record_id, func.max(model.sequence).label("sequence"))
                .where(
                    model.inventory_record_id.in_(identifiers),
                    model.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
                )
                .group_by(model.inventory_record_id)
                .subquery()
            )
            for record_id, decision_id in self._session.execute(
                select(model.inventory_record_id, model.id).join(
                    latest,
                    (model.inventory_record_id == latest.c.inventory_record_id)
                    & (model.sequence == latest.c.sequence),
                )
            ):
                newest[int(record_id)] = str(decision_id)
        return frozenset(
            row.decision_id
            for row in approved
            if row.inventory_record_id in waiting
            and newest.get(row.inventory_record_id) == row.decision_id
        )

    def apply_events_of_decisions(self, decision_ids: Iterable[str]) -> dict[str, tuple[int, ...]]:
        """Each decision's file Apply events (their sequences), from the decision index alone.

        The index ``ix_file_event_apply_decision_id`` holds each file Apply event's decision and
        sequence, so no event is read (a deferred seek that never happens); sorted decisions keep
        the walk over neighbouring index pages. The kind is a literal so SQLite proves the
        partial index, and the index is named (INDEXED BY) so no statistics plan it otherwise.
        0.8.36 (part JX): the column alone; the union with the JSON expression of 0064 (NULL for
        every compressed payload) was planned, with production's statistics, as a temporary index
        of the whole journal per chunk (36-46 s for 400 decisions).
        """

        events: dict[str, list[int]] = {}
        for chunk in _chunks(sorted(set(decision_ids))):
            values = ", ".join(f"(:decision{index})" for index in range(len(chunk)))
            statement = text(
                f"WITH wanted(decision) AS (VALUES {values}) "  # nosec B608
                "SELECT wanted.decision, file_transaction_events.sequence FROM wanted "
                f"CROSS JOIN file_transaction_events INDEXED BY {_APPLY_DECISION_INDEX} "
                "WHERE transaction_kind = 'file_apply' "
                f"AND {APPLY_DECISION_COLUMN} = wanted.decision"
            )
            for decision, sequence in self._session.execute(
                statement, {f"decision{index}": value for index, value in enumerate(chunk)}
            ):
                events.setdefault(str(decision), []).append(int(sequence))
        return {decision: tuple(sorted(values)) for decision, values in events.items()}

    def events_at(self, sequences: Iterable[int]) -> dict[int, tuple[str, str, datetime]]:
        """Each of these file events' operation, type and moment (by sequence: one row each)."""

        model = FileTransactionEventModel
        found: dict[int, tuple[str, str, datetime]] = {}
        unique = sorted(set(sequences))
        for start in range(0, len(unique), _CHUNK):
            for sequence, operation, event_type, occurred_at in self._session.execute(
                select(
                    model.sequence, model.operation_id, model.event_type, model.occurred_at
                ).where(model.sequence.in_(unique[start : start + _CHUNK]))
            ):
                found[int(sequence)] = (
                    str(operation),
                    str(event_type),
                    _required_time(occurred_at),
                )
        return found

    def member_facts(self, members: Sequence[str]) -> dict[str, FileWriteFacts]:
        """One batch's members' facts, read as a range of the journal (``_member_range``)."""

        facts: dict[str, FileWriteFacts] = {}
        for operation, document in self._member_range(members, _MEMBER_PAYLOADS_SQL):
            fact = _fact_from_payload(str(operation), document)
            if fact is not None:
                facts[fact.operation_id] = fact
        missing = [member for member in members if member not in facts]
        if missing:
            facts.update(self.file_write_facts(missing))
        return facts

    def member_search(
        self, members: Sequence[str], words: Sequence[str]
    ) -> tuple[dict[str, tuple[str | None, str | None]], dict[str, FileWriteFacts]]:
        """One batch's members for a search: every member's paths, and the facts of those whose
        payload holds one of the search's words, from one read of the range.

        A search's plain words (lower-case ASCII without quotes or backslashes, ``plain_word``)
        appear in the payload's text as they are when a member's title, artist, album or folders
        hold them (the payload is ASCII; only quotes, backslashes and other characters are
        escaped), so only those members are parsed. A member outside the batch's range is read
        by operation, whatever it holds.
        """

        paths: dict[str, tuple[str | None, str | None]] = {}
        facts: dict[str, FileWriteFacts] = {}
        for operation, document in self._member_range(members, _MEMBER_PAYLOADS_SQL):
            found = _paths_from_payload(document)
            if found is None:
                continue
            paths[str(operation)] = found
            if isinstance(document, str):
                lowered = document.lower()
                if any(word in lowered for word in words):
                    fact = _fact_from_payload(str(operation), document)
                    if fact is not None:
                        facts[fact.operation_id] = fact
        missing = [member for member in members if member not in paths]
        if missing:
            for operation, fact in self.file_write_facts(missing).items():
                facts[operation] = fact
                paths[operation] = (fact.source, fact.target)
        return paths, facts

    def member_paths(self, members: Sequence[str]) -> dict[str, tuple[str | None, str | None]]:
        """One batch's members' source and target paths alone: all a row needs for its moved
        count and folder words, without parsing each member's manifest (half the work of
        ``member_facts``)."""

        paths: dict[str, tuple[str | None, str | None]] = {}
        for operation, document in self._member_range(members, _MEMBER_PAYLOADS_SQL):
            found = _paths_from_payload(document)
            if found is not None:
                paths[str(operation)] = found
        missing = [member for member in members if member not in paths]
        if missing:
            paths.update(
                (operation, (fact.source, fact.target))
                for operation, fact in self.file_write_facts(missing).items()
            )
        return paths

    def _member_range(self, members: Sequence[str], statement: str) -> list[tuple[Any, ...]]:
        """The rows of ``statement`` for these members' committed events, read as one range.

        A batch writes its members one after the other, so their committed events lie between
        the first and the last member's events: two lookups find that range and one walk of the
        committed events in it (the ``(event_type, sequence)`` index) reads them, instead of one
        random lookup per member; a member outside the range is read by operation by the
        caller. A plain cursor: thousands of rows without the ORM's row processing.
        """

        if not members:
            return []
        model = FileTransactionEventModel
        bounds = self._session.execute(
            select(func.min(model.sequence), func.max(model.sequence)).where(
                model.operation_id.in_({members[0], members[-1]})
            )
        ).one()
        # MIN over an empty set is NULL even for a non-nullable sequence column.
        if cast(int | None, bounds[0]) is None:
            return []
        wanted = set(members)
        rows = (
            self._session.connection()
            .exec_driver_sql(statement, (int(bounds[0]), int(bounds[1])))
            .fetchall()
        )
        return [tuple(row) for row in rows if row[0] in wanted]

    def bulk_members(self, operation_ids: Iterable[str]) -> dict[str, tuple[str, ...]]:
        """Each batch's member file operations, from its intent."""

        model = BulkFileTransactionEventModel
        members: dict[str, tuple[str, ...]] = {}
        for chunk in _chunks(operation_ids):
            for operation_id, document in self._session.execute(
                select(
                    model.operation_id,
                    func.json_extract(model.payload_document, "$.member_operation_ids"),
                ).where(
                    model.operation_id.in_(chunk),
                    _by_operation(model.event_type) == "INTENT_RECORDED",
                )
            ):
                members[str(operation_id)] = tuple(_strings(document))
        return members

    def journal_steps(
        self, operations: Iterable[tuple[StepJournal, str]]
    ) -> tuple[JournalStep, ...]:
        """Every event of these transactions, oldest first within each operation."""

        by_journal: dict[StepJournal, list[str]] = {}
        for journal, operation_id in operations:
            by_journal.setdefault(journal, []).append(operation_id)
        steps: list[JournalStep] = []
        for journal, identifiers in by_journal.items():
            model = _STEP_MODELS[journal]
            for chunk in _chunks(identifiers):
                recovery = journal == "recovery"
                for (
                    operation_id,
                    event_index,
                    event_type,
                    occurred_at,
                    kind,
                    path,
                    parent,
                    cover,
                ) in self._session.execute(
                    select(
                        model.operation_id,
                        model.event_index,
                        model.event_type,
                        model.occurred_at,
                        model.transaction_kind if recovery else literal(""),
                        func.json_extract(model.payload_document, "$.source_path")
                        if recovery
                        else literal(""),
                        func.json_extract(model.payload_document, "$.details.parent_operation_id")
                        if recovery
                        else literal(""),
                        _cover_step(journal, model),
                    )
                    .where(model.operation_id.in_(chunk))
                    .order_by(model.operation_id, model.event_index)
                ):
                    steps.append(
                        JournalStep(
                            journal=journal,
                            operation_id=str(operation_id),
                            event_index=int(event_index),
                            event_type=str(event_type),
                            occurred_at=_required_time(occurred_at),
                            recovery_kind=_text(kind) or "",
                            source_path=_text(path) or "",
                            parent=_text(parent) or "",
                            cover=_cover_facts(cover),
                        )
                    )
        return tuple(steps)

    def playlists_left(
        self, journal: StepJournal, operation_ids: Iterable[str]
    ) -> tuple[PlaylistLeft, ...]:
        """0.9.10: the playlists that these Undos left as they are, once each."""

        found: dict[Path, PlaylistLeft] = {}
        if journal == "bulk":
            group = BulkFileTransactionEventModel
            members: dict[str, None] = {}
            for chunk in _chunks(operation_ids):
                for planned, undone in self._session.execute(
                    select(
                        func.json_extract(group.payload_document, "$.undo_operation_ids"),
                        func.json_extract(group.payload_document, "$.undo_operation_id"),
                    ).where(
                        group.operation_id.in_(chunk),
                        _by_operation(group.event_type).in_(("INTENT_RECORDED", "MEMBER_UNDONE")),
                    )
                ):
                    # 0.9.10: a song that startup had to try again has another Undo than planned.
                    members.update(dict.fromkeys([undone] if undone else _strings(planned)))
            return self.playlists_left("file", members)
        for chunk in _chunks(operation_ids):
            if journal == "file":
                files = FileTransactionEventModel
                left = func.json_extract(files.payload_document, f"$.{PLAYLISTS_LEFT}")
                query = select(left).where(
                    files.operation_id.in_(chunk),
                    _by_operation(files.event_type).in_(_TERMINAL_FILE_EVENTS),
                    left.is_not(None),
                )
            elif journal == "filename":
                report = FilenameRecoveryEventModel
                query = select(func.json_extract(report.evidence_document, "$.items")).where(
                    report.operation_id.in_(chunk), report.position == REPORT
                )
            elif journal == "recovery":
                moves = DuplicateRecoveryEventModel
                query = select(
                    func.json_array(
                        func.json(payload_path("$.details.playlist_undo.left")),
                        func.json(payload_path(f"$.details.{PLAYLISTS_LEFT}")),
                        payload_path("$.source_path"),
                        payload_path("$.details.playlist_successor.path"),
                    )
                ).where(
                    moves.operation_id.in_(chunk),
                    _by_operation(moves.event_type) == "COMPLETED",
                )
            else:
                return ()
            for document in self._session.scalars(query):
                rows = json.loads(document or "[]")
                songs = ""
                successor = ""
                if journal == "recovery":
                    rows, source, successor = rows[:2], rows[2], rows[3]
                    if source and successor:
                        songs = f'"{source}", "{successor}"'
                    rows = [each for part in rows for each in part or ()]
                # A Rename that stopped has a report of another kind in the same place.
                named = [each for each in rows if isinstance(each, str) or "code" in each]
                for each in playlists_left_from(named):
                    if songs and each.code == "playlist_changed":
                        prior = found.get(each.path)
                        paths = f"{prior.songs}, {songs}" if prior and prior.songs else songs
                        each = replace(each, songs=paths, kept_copy=successor)
                    found[each.path] = each
        return worth_naming(found.values())

    def shared_album_move_targets(
        self, journal: Literal["file", "filename"], operation_ids: Iterable[str]
    ) -> tuple[str, ...]:
        """The grouped shared-image receipt's audio target, read only for Activity details."""

        model: type[FileTransactionEventModel] | type[FilenameRenameEventModel]
        manifest: ColumnElement[Any]
        if journal == "file":
            model = FileTransactionEventModel
            kind = "file_apply"
            manifest = func.json_extract(model.payload_document, "$.manifest_document")
            target = func.json_extract(model.payload_document, "$.target")
        else:
            model = FilenameRenameEventModel
            kind = "filename_apply"
            manifest = func.json_extract(model.payload_document, "$.plan_document")
            manifest = case((func.json_valid(manifest), manifest), else_="null")
            target = func.json_extract(manifest, "$.members[0].target_path")
        paths: list[str] = []
        for chunk in _chunks(operation_ids):
            for path in self._session.scalars(
                select(target).where(
                    model.operation_id.in_(chunk),
                    model.transaction_kind == kind,
                    _by_operation(model.event_type).in_(_TERMINAL_FILE_EVENTS),
                    case(
                        (
                            func.json_valid(manifest),
                            func.json_array_length(manifest, "$.folder_departures"),
                        ),
                        else_=0,
                    )
                    > 0,
                )
            ):
                if isinstance(path, str):
                    paths.append(path)
        return tuple(paths)

    def removal_details(self, operation_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """A removal's file, time, batch and outcome from its completed event."""

        model = DuplicateRecoveryEventModel
        details: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(operation_ids):
            for (
                operation_id,
                message,
                size,
                destination,
                path,
                kept,
                labels,
                batch,
                occurred_at,
            ) in self._session.execute(
                select(
                    model.operation_id,
                    func.json_extract(model.payload_document, "$.message"),
                    func.json_extract(model.payload_document, "$.details.size_bytes"),
                    func.json_extract(model.payload_document, "$.details.destination"),
                    func.json_extract(model.payload_document, "$.source_path"),
                    func.json_extract(model.payload_document, "$.details.duplicate_kept_path"),
                    func.json_extract(
                        model.payload_document,
                        "$.details.duplicate_removed_song",
                        "$.details.duplicate_kept_song",
                        "$.details.recovery_path",
                        "$.details.playlist_edits",
                        "$.details.duplicate_proof_kind",
                        "$.details.duplicate_kept_by",
                        "$.details.duplicate_retained_paths",
                        "$.details.duplicate_user_data_carry_id",
                    ),
                    func.json_extract(model.payload_document, "$.details.batch_operation_id"),
                    model.occurred_at,
                ).where(
                    model.operation_id.in_(chunk),
                    _by_operation(model.event_type) == "COMPLETED",
                )
            ):
                removed_song, kept_song, recovery, playlists, proof, by, copies, carry = json.loads(
                    labels
                )
                primary, replacement = _removal_paths(_text(kept), proof, by, copies)
                details[str(operation_id)] = {
                    "removed_song": _song(removed_song),
                    "kept_song": _song(kept_song),
                    "recovery": _text(recovery),
                    "playlists": playlists,
                    "message": _text(message),
                    "size_bytes": size if isinstance(size, int) else None,
                    "destination": _text(destination),
                    "path": _text(path),
                    "kept": primary,
                    "replacement": replacement,
                    "carry": _text(carry),
                    "batch": _text(batch),
                    "occurred_at": _required_time(occurred_at),
                }
        # A retained path alone does not prove a Plex transfer. Only a completed
        # carry with verified added plays can name the recipient in history.
        recipients: dict[str, str] = {}
        for chunk in _chunks(item["carry"] for item in details.values() if item["carry"]):
            recipients.update(
                self._session.execute(
                    text(
                        "SELECT carry_id, target_path FROM duplicate_user_data_events "
                        "WHERE carry_id IN (SELECT value FROM json_each(:ids)) "
                        "AND event_type = 'CARRIED' "
                        "AND json_type(payload_document, '$.details.applied.plays_added') "
                        "= 'integer' "
                        "AND json_extract(payload_document, '$.details.applied.plays_added') > 0"
                    ),
                    {"ids": json.dumps(chunk)},
                )
                .tuples()
                .all()
            )
        for item in details.values():
            item["plays_to"] = recipients.get(item.pop("carry"))
        return details

    def library_names(self, paths: Iterable[str]) -> dict[str, str]:
        """Current Library labels only. A path can have been reused since the write."""
        from beatneat.db.inventory_scope import normalize_path

        keys = {path: normalize_path(path) for path in paths if path and "\x00" not in path}
        model = InventoryRecordModel
        labels: dict[str, str] = {}
        for chunk in _chunks(keys.values()):
            for key, title, artist, album in self._session.execute(
                select(model.normalized_path, model.title, model.artist, model.album).where(
                    model.normalized_path.in_(chunk)
                )
            ):
                labels[key] = " · ".join(value for value in (title, artist, album) if value)
        return {path: labels[key] for path, key in keys.items() if labels.get(key)}


def _removal_paths(
    successor: str | None, proof: object, by: object, copies: object
) -> tuple[str | None, str | None]:
    """Look-alikes labels the first staying song, even with a different format match."""
    if (
        successor
        and proof == "same_fingerprint"
        and by == "you"
        and isinstance(copies, list)
        and len(copies) > 1
        and isinstance(copies[0], dict)
        and copies[0].get("rank") == 1
    ):
        primary = _text(copies[0].get("path"))
        if (
            primary
            and primary != successor
            and any(isinstance(copy, dict) and copy.get("path") == successor for copy in copies[1:])
        ):
            return primary, successor
    return successor, None


def _song(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) != 3:
        return ()
    return tuple(item if isinstance(item, str) else "" for item in value)


def _fact_columns(model: Any, manifest: Any) -> tuple[Any, ...]:
    return (
        func.json_extract(model.payload_document, "$.source"),
        func.json_extract(model.payload_document, "$.target"),
        func.json_extract(manifest, "$.decision_id"),
        func.json_extract(manifest, "$.managed_values.title"),
        func.json_extract(manifest, "$.managed_values.artist"),
        func.json_extract(manifest, "$.managed_values.album"),
        func.json_extract(manifest, "$.managed_values.letter_run_id"),
    )


def _fact(row: Any) -> FileWriteFacts:
    operation_id, source, target, decision, title, artist, album, letter_run = row
    return FileWriteFacts(
        operation_id=str(operation_id),
        source=_text(source),
        target=_text(target),
        decision_id=_text(decision),
        title=_text(title),
        artist=_text(artist),
        album=_text(album),
        letter_repair=bool(letter_run),
    )


_DECODER: Final = json.JSONDecoder()


def plain_word(word: str) -> bool:
    """A search word ``member_search`` can find in payload text: lower-case ASCII without
    quotes or backslashes."""

    return word.isascii() and word == word.lower() and '"' not in word and "\\" not in word


def _payload_string(document: str, key: str) -> str | None:
    """The string value of ``"key":`` in canonical JSON text, or None.

    Inside a JSON string every quote is escaped, so ``"key":`` matches a key, never text; the
    payload's and manifest's keys searched here occur once (a nested manifest's are escaped).
    """

    position = document.find(f'"{key}":"')
    if position < 0:
        return None
    value, _end = _DECODER.raw_decode(document, position + len(key) + 3)
    return value if isinstance(value, str) else None


def _paths_from_payload(document: Any) -> tuple[str | None, str | None] | None:
    if not isinstance(document, str):
        return None
    if not document.startswith('{"'):
        fact = _parsed_fact("", document)
        return None if fact is None else (fact.source, fact.target)
    try:
        return (
            _text(_payload_string(document, "source")),
            _text(_payload_string(document, "target")),
        )
    except ValueError:
        return None


# The manifest inside a payload is a JSON string, so its keys appear escaped (\"key\":). It is
# canonical too (``serialize_mutation_manifest``: sorted keys), so ``managed_values`` is followed
# by ``manifest_id``.
_ESCAPED_DECISION: Final = '\\"decision_id\\":\\"'
_ESCAPED_VALUES: Final = '\\"managed_values\\":{'
_ESCAPED_AFTER_VALUES: Final = ',\\"manifest_id\\":'


def _fact_from_payload(operation_id: str, document: Any) -> FileWriteFacts | None:
    """A committed event's facts from its payload text (``file_write_facts``'s fields; None when
    the payload or its manifest is not valid JSON, as there).

    Canonical text is read in place: the payload's source and target, and from the escaped
    manifest only its decision and its ``managed_values`` object (decoded twice, a few hundred
    characters, instead of the whole manifest). Anything else is parsed whole.
    """

    if not isinstance(document, str) or not document.startswith('{"'):
        return _parsed_fact(operation_id, document)
    try:
        manifest = document.find('"manifest_document":"{')
        values = document.find(_ESCAPED_VALUES, manifest)
        after = document.find(_ESCAPED_AFTER_VALUES, values)
        if manifest < 0 or values < 0 or after < 0:
            return _parsed_fact(operation_id, document)
        # The object's escaped text, as a JSON string literal: decoded, the manifest's text of it.
        escaped = document[values + len(_ESCAPED_VALUES) - 1 : after]
        written = json.loads(json.loads(f'"{escaped}"'))
        if not isinstance(written, dict):
            return _parsed_fact(operation_id, document)
        decision: str | None = None
        start = document.find(_ESCAPED_DECISION, manifest, values)
        if start >= 0:
            start += len(_ESCAPED_DECISION)
            end = document.find('\\"', start)
            decision = document[start:end] if end > start else None
        return FileWriteFacts(
            operation_id=operation_id,
            source=_text(_payload_string(document, "source")),
            target=_text(_payload_string(document, "target")),
            decision_id=_text(decision),
            title=_text(written.get("title")),
            artist=_text(written.get("artist")),
            album=_text(written.get("album")),
            letter_repair=bool(written.get("letter_run_id")),
        )
    except ValueError:
        return _parsed_fact(operation_id, document)


def _parsed_fact(operation_id: str, document: Any) -> FileWriteFacts | None:
    """``_fact_from_payload`` the long way: the payload and its manifest parsed whole."""

    try:
        payload = json.loads(document)
        manifest = json.loads(payload["manifest_document"])
    except (TypeError, ValueError, KeyError):
        return None
    if not isinstance(payload, dict) or not isinstance(manifest, dict):
        return None
    values = manifest.get("managed_values")
    written = values if isinstance(values, dict) else {}
    return FileWriteFacts(
        operation_id=operation_id,
        source=_text(payload.get("source")),
        target=_text(payload.get("target")),
        decision_id=_text(manifest.get("decision_id")),
        title=_text(written.get("title")),
        artist=_text(written.get("artist")),
        album=_text(written.get("album")),
        letter_repair=bool(written.get("letter_run_id")),
    )


def _by_operation(event_type: Any) -> ColumnElement[str]:
    """``event_type`` for a filter that must not drive the index walk (``event_type || ''``).

    The journals index ``(event_type, sequence)`` and ``(operation_id, event_index)``; a
    query that names its operations must walk the second.
    """

    return event_type.concat("")  # type: ignore[no-any-return]


def _chunks(values: Iterable[str]) -> Iterator[list[str]]:
    unique = list(dict.fromkeys(value for value in values if value))
    for start in range(0, len(unique), _CHUNK):
        yield unique[start : start + _CHUNK]


def _required_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    raise ValueError("A journal event has no timestamp.")


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _strings(document: Any) -> list[str]:
    if not isinstance(document, str):
        return []
    try:
        values = json.loads(document)
    except ValueError:
        return []
    return [value for value in values if isinstance(value, str)] if isinstance(values, list) else []


__all__ = [
    "APPLY_DECISION_COLUMN",
    "MAX_DECISIONS",
    "ActivityRepository",
    "DecisionFacts",
    "DecisionRow",
    "FileWriteFacts",
    "JournalStep",
    "StepJournal",
    "plain_word",
]
