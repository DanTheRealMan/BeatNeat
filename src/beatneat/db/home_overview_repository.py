"""Read-only facts the desktop's Home shows (0.8.4 part B).

Two reads: the library's size (current tracks, albums, artists and the last completed scan) and
the newest terminal events of the transaction journals the desktop can undo (managed tag and path
Applies, batches, cover embeds, filename renames and recoverable removals, with their Undos).

Both are bounded and indexed: the counts read one table once, and each journal is read newest
first through its ``(event_type, sequence)`` index with a limit, extracting only the few payload
fields a summary needs (a payload can hold a 64 KiB manifest). Nothing here writes.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any, Final, Literal

from sqlalchemy import Select, case, func, literal, select, text
from sqlalchemy.orm import Session

from beatneat.application.gui_yield import pause_for_gui
from beatneat.db.analytics_expressions import nonempty, owner_name
from beatneat.db.folded_text import folded_name
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    BulkFileTransactionEventModel,
    DuplicateRecoveryEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
    ScanJobModel,
)
from beatneat.db.review_execution_repository import grouped_metadata_decision
from beatneat.db.undo_eligibility import (
    COMMITTED_APPLY_EVENTS,
    newest_undoable_sequence,
)
from beatneat.db.undo_eligibility import (
    JournalHead as JournalEventHead,
)
from beatneat.domain.pipeline import IdentificationState

JournalName = Literal["file", "bulk", "artwork", "filename", "recovery"]

# The terminal events that mean an Apply or an Undo took effect.
_COMMITTED: Final = ("COMMITTED", "RECOVERED_COMMITTED")
_COMPLETED: Final = ("COMPLETED",)
MAX_JOURNAL_HEADS: Final = 1000
# Rows of a journal read at a time while looking for the Apply its Undo would reverse.
_UNDO_WALK_PAGE: Final = 500


@dataclass(frozen=True, slots=True)
class _UndoRule:
    """Which Apply a journal's Undo reverses: each store's ``latest_undoable_apply`` rule."""

    model: Any
    table: str
    apply_kind: str
    undo_kind: str
    apply_events: frozenset[str]
    # The latest events of an Undo that leave its Apply undoable again (a failed claim);
    # None: only a committed Undo consumes its Apply (filename renames).
    failed_undo_events: frozenset[str] | None

    def consumes(self, event_type: str) -> bool:
        if self.failed_undo_events is None:
            return event_type == "COMMITTED"
        return event_type not in self.failed_undo_events


# The rules of ``FileTransactionEventStore``, ``BulkFileTransactionEventStore``,
# ``ArtworkTransactionEventStore`` and ``FilenameRenameEventStore.latest_undoable_apply``
# (their tests pin both sides to the same answer).
_UNDO_RULES: Final[dict[str, _UndoRule]] = {
    "file": _UndoRule(
        FileTransactionEventModel,
        "file_transaction_events",
        "file_apply",
        "file_undo",
        COMMITTED_APPLY_EVENTS,
        frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}),
    ),
    "bulk": _UndoRule(
        BulkFileTransactionEventModel,
        "bulk_file_transaction_events",
        "bulk_file_apply",
        "bulk_file_undo",
        COMMITTED_APPLY_EVENTS,
        frozenset({"ROLLED_BACK", "RECOVERED_ROLLED_BACK"}),
    ),
    "artwork": _UndoRule(
        ArtworkTransactionEventModel,
        "artwork_transaction_events",
        "artwork_apply",
        "artwork_undo",
        COMMITTED_APPLY_EVENTS,
        frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}),
    ),
    "filename": _UndoRule(
        FilenameRenameEventModel,
        "filename_rename_events",
        "filename_apply",
        "filename_undo",
        frozenset({"COMMITTED"}),
        None,
    ),
}


# The naming template of Files named as another format (``CONTENT_EXTENSION_TEMPLATE`` in
# ``application/filename_rename``), as it stands in the plan inside a rename's payload.
_FORMAT_RENAME: Final = r"\"naming_template\":\"content-extension:v1\""


@dataclass(frozen=True, slots=True)
class LibraryStatusCounts:
    """The library's size as Home's status line shows it."""

    tracks: int
    albums: int
    artists: int
    last_scan_at: datetime | None
    size_bytes: int = 0
    # 0.9.11: any song here was identified, so Home shows no first step, whatever Library's
    # folders are at the moment.
    identified: bool = False


@dataclass(frozen=True, slots=True)
class JournalHead:
    """One terminal event of a journal, with the payload fields a summary needs."""

    journal: JournalName
    sequence: int
    operation_id: str
    parent_operation_id: str | None
    transaction_kind: str
    occurred_at: datetime
    # A file event's source and target, a cover's or removal's source path.
    source: str | None = None
    target: str | None = None
    # A batch's or rename's member count.
    member_count: int | None = None
    # 0.8.9 (Activity): a file event's written values, from its manifest, when asked for
    # (``journal_heads(written_values=True)``) and the manifest is valid JSON: the decision
    # that authorized the write and the title, artist and album it wrote.
    written: tuple[str | None, str | None, str | None, str | None] | None = None
    # 0.8.67 (Activity): where a file write keeps its original, asked for with ``written``.
    # 0.9.9: and where a cover write does.
    backup: str | None = None
    removal_batch: str | None = None
    letter_repair: bool = False
    # 0.9.9: a rename by Files named as another format, which has an Undo of its own.
    format_rename: bool = False
    selection_id: str | None = None


class HomeOverviewRepository:
    """Bounded read-only queries for the desktop's Home."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def library_status(self) -> LibraryStatusCounts:
        """Current tracks, distinct albums and artists, and the last completed scan."""

        record = InventoryRecordModel
        library = library_files(self._session)
        tracks, size_bytes = self._session.execute(
            select(func.count(record.id), func.coalesce(func.sum(record.size_bytes), 0)).where(
                *library
            )
        ).one()
        # An album is an album artist (else the track artist) and an album title; an artist is
        # the album artist, else the track artist. SQLite leaves few different spellings, and
        # these are compared as everywhere else (``db/folded_text``).
        names = self._session.execute(
            select(func.lower(owner_name(record)), func.lower(nonempty(record.album)))
            .where(*library)
            .distinct()
        )
        found = {(folded_name(owner or ""), folded_name(album or "")) for owner, album in names}
        artists = len({owner for owner, _album in found if owner})
        albums = sum(1 for _owner, album in found if album)
        last_scan = self._session.scalar(
            select(func.max(ScanJobModel.finished_at)).where(ScanJobModel.status == "completed")
        )
        identified = self._session.scalar(
            select(record.id)
            .where(*library, record.identification_state == IdentificationState.IDENTIFIED.value)
            .limit(1)
        )
        return LibraryStatusCounts(
            tracks=int(tracks),
            albums=int(albums),
            artists=int(artists),
            last_scan_at=_aware(last_scan),
            size_bytes=int(size_bytes),
            identified=identified is not None,
        )

    def journal_heads(
        self,
        *,
        limit: int = 200,
        written_values: bool = False,
        include_boundary: bool = False,
        newest_file_sequence: int | None = None,
    ) -> tuple[JournalHead, ...]:
        """The newest ``limit`` terminal events of each undoable journal, newest first each.

        ``written_values`` (Activity) also reads each file event's written values (``written``)
        from the same rows, so the rows need not be read again by operation.
        With `include_boundary`, also read one older event per journal when available.
        ``newest_file_sequence`` leaves out the file events after it: the journal as it stood
        when a row's newest song was written (a Review Undo that goes on).
        """

        if isinstance(limit, bool) or not 1 <= limit <= MAX_JOURNAL_HEADS:
            raise ValueError(f"Journal head limit must be between 1 and {MAX_JOURNAL_HEADS}.")
        limit += int(include_boundary)
        heads: list[JournalHead] = []
        heads.extend(
            self._file_heads(limit, written_values=written_values, through=newest_file_sequence)
        )
        heads.extend(self._bulk_heads(limit))
        heads.extend(self._artwork_heads(limit))
        heads.extend(self._filename_heads(limit))
        heads.extend(self._recovery_heads(limit))
        return tuple(heads)

    def file_writes(self, operation_ids: Sequence[str]) -> tuple[JournalHead, ...]:
        """The heads of these file writes with their written values, however old they are."""

        if not operation_ids:
            return ()
        return tuple(
            self._file_heads(len(operation_ids), written_values=True, operations=operation_ids)
        )

    def file_write_sequence(self, operation_id: str) -> int | None:
        """Where in its journal this file write was committed."""

        model = FileTransactionEventModel
        return self._session.scalar(
            select(func.max(model.sequence)).where(
                model.operation_id == operation_id,
                model.event_type.in_(_COMMITTED),
                model.transaction_kind == "file_apply",
            )
        )

    def undo_targets(self) -> dict[str, str]:
        """Per journal, the Apply its latest Undo would reverse (``latest_undo_targets``).

        0.8.9 (Activity and Tools): walked from the newest event back, a page at a time,
        stopping at the answer (``undo_eligibility.newest_undoable_sequence``); reading
        five columns of every event of four journals took 7 s on a production database.
        """

        targets: dict[str, str] = {}
        for journal in _UNDO_RULES:
            found = self._newest_undoable(journal)
            if found is not None:
                targets[journal] = found[1]
        return targets

    def undoable_sequence(self, journal: str, *, excluding: str | None = None) -> int | None:
        """The sequence of the event of the Apply ``journal``'s Undo would reverse, else None.

        0.8.33: each store's ``latest_undoable_apply`` reads it this way (newest first, a page at
        a time, stopping at the answer) instead of five columns of every event: the desktop's
        restart-safe Undo read all 1.29 million file events at each start, and its Python held
        the GIL from the window for minutes.
        """

        found = self._newest_undoable(journal, excluding=excluding)
        return None if found is None else found[0]

    def _newest_undoable(
        self, journal: str, *, excluding: str | None = None
    ) -> tuple[int, str] | None:
        rule = _UNDO_RULES[journal]
        operations: dict[int, str] = {}
        rows = self._newest_events(rule.model)
        if excluding is not None:
            rows = (row for row in rows if row[1] != excluding)
        sequence = newest_undoable_sequence(
            self._remembered(rows, operations),
            apply_kind=rule.apply_kind,
            undo_kind=rule.undo_kind,
            apply_events=rule.apply_events,
            undo_consumes=rule.consumes,
            consuming_undo_elsewhere=partial(self._consuming_undo, rule),
        )
        return None if sequence is None else (sequence, operations[sequence])

    @staticmethod
    def _remembered(
        rows: Iterator[JournalEventHead], operations: dict[int, str]
    ) -> Iterator[JournalEventHead]:
        for row in rows:
            operations[row[0]] = row[1]
            yield row

    def _newest_events(self, model: Any) -> Iterator[JournalEventHead]:
        cursor: int | None = None
        while True:
            statement = select(
                model.sequence,
                model.operation_id,
                model.parent_operation_id,
                model.transaction_kind,
                model.event_type,
            )
            if model is FileTransactionEventModel:
                statement = statement.where(~grouped_metadata_decision(model.manifest_decision_id))
            if cursor is not None:
                statement = statement.where(model.sequence < cursor)
            rows = self._session.execute(
                statement.order_by(model.sequence.desc()).limit(_UNDO_WALK_PAGE)
            ).all()
            if not rows:
                return
            if cursor is not None:
                # 0.8.33: a long walk (a background read) lets the GUI thread take the GIL
                # between pages. 0.8.34 (part SB): it pauses while the GUI thread is busy.
                pause_for_gui()
            for sequence, operation, parent, kind, event_type in rows:
                yield (
                    int(sequence),
                    str(operation),
                    None if parent is None else str(parent),
                    str(kind),
                    str(event_type),
                )
            cursor = int(rows[-1][0])

    def _consuming_undo(self, rule: _UndoRule, operation: str) -> bool:
        """Whether an Undo whose latest event consumes ``operation`` exists in the journal.

        The Undo kind is a literal, so SQLite proves the partial index
        ``ix_<journal>_event_undo_parent`` where there is one (files and covers).
        """

        latest: dict[str, tuple[int, str]] = {}
        for undo, sequence, event_type in self._session.execute(
            text(
                f"SELECT operation_id, sequence, event_type FROM {rule.table} "  # nosec B608
                f"WHERE parent_operation_id = :operation AND transaction_kind = '{rule.undo_kind}'"
            ),
            {"operation": operation},
        ):
            known = latest.get(str(undo))
            if known is None or int(sequence) > known[0]:
                latest[str(undo)] = (int(sequence), str(event_type))
        return any(rule.consumes(event_type) for _sequence, event_type in latest.values())

    def bulk_member_operation_ids(self, operation_ids: tuple[str, ...]) -> dict[str, list[str]]:
        """Each batch's member file operations, from its intent (a later event shares them)."""

        if not operation_ids:
            return {}
        model = BulkFileTransactionEventModel
        rows = self._session.execute(
            select(
                model.operation_id,
                func.json_extract(model.payload_document, "$.member_operation_ids"),
            ).where(
                model.operation_id.in_(operation_ids),
                # Not an index term: the walk must be by operation (``activity_repository``).
                model.event_type.concat("") == "INTENT_RECORDED",
            )
        )
        members: dict[str, list[str]] = {}
        for operation_id, document in rows:
            members[str(operation_id)] = _string_list(document)
        return members

    def _newest(
        self, model: Any, statement: Select[Any], event_types: tuple[str, ...], limit: int
    ) -> list[Any]:
        """The newest ``limit`` rows of ``statement`` among events of ``event_types``.

        One indexed walk per event type (``(event_type, sequence)`` newest first, stopping at the
        limit): an ``IN`` over the types would make SQLite read and sort every matching event,
        payload extractions included, before the limit applies.
        """

        rows: list[Any] = []
        for event_type in event_types:
            rows.extend(
                self._session.execute(
                    statement.where(model.event_type == event_type)
                    .order_by(model.sequence.desc())
                    .limit(limit)
                )
            )
        rows.sort(key=lambda row: int(row[0]), reverse=True)
        return rows[:limit]

    def _file_heads(
        self,
        limit: int,
        *,
        written_values: bool = False,
        through: int | None = None,
        operations: Sequence[str] | None = None,
    ) -> list[JournalHead]:
        """0.8.37 (part SC): each head's payload is decoded once. The payload is compressed
        (0.8.31) and every reference to it in a statement inflated it again, seven times a head
        for Activity's written values (2,000 heads a read); the newest heads of each event type
        are now taken with their payload in a materialized step and the fields read from that,
        with the same expressions, so every value is the one before."""

        model = FileTransactionEventModel
        rows: list[Any] = []
        for event_type in _COMMITTED:
            newest = (
                select(
                    model.sequence,
                    model.operation_id,
                    model.parent_operation_id,
                    model.transaction_kind,
                    model.occurred_at,
                    model.payload_document.label("document"),
                )
                .where(
                    *(
                        (model.event_type == event_type,)
                        if operations is None
                        # Not an index term: the walk must be by operation.
                        else (
                            model.operation_id.in_(operations),
                            model.event_type.concat("") == event_type,
                        )
                    ),
                    *(() if through is None else (model.sequence <= through,)),
                )
                .order_by(model.sequence.desc())
                .limit(limit)
                .cte(f"newest_{event_type.lower()}")
                .prefix_with("MATERIALIZED")
            )
            document = newest.c.document
            manifest = func.json_extract(document, "$.manifest_document")
            valid = func.json_valid(manifest)
            written = (
                [
                    valid,
                    *(
                        case((valid == 1, func.json_extract(manifest, path)), else_=None)
                        for path in (
                            "$.decision_id",
                            "$.managed_values.title",
                            "$.managed_values.artist",
                            "$.managed_values.album",
                        )
                    ),
                    func.json_extract(document, "$.backup"),
                    case(
                        (valid == 1, func.json_extract(manifest, "$.managed_values.letter_run_id"))
                    ),
                ]
                if written_values
                else []
            )
            rows.extend(
                self._session.execute(
                    select(
                        newest.c.sequence,
                        newest.c.operation_id,
                        newest.c.parent_operation_id,
                        newest.c.transaction_kind,
                        newest.c.occurred_at,
                        func.json_extract(document, "$.source"),
                        func.json_extract(document, "$.target"),
                        *written,
                    ).order_by(newest.c.sequence.desc())
                )
            )
        rows.sort(key=lambda row: int(row[0]), reverse=True)
        rows = rows[:limit]
        return [
            JournalHead(
                journal="file",
                sequence=int(row[0]),
                operation_id=str(row[1]),
                parent_operation_id=_text(row[2]),
                transaction_kind=str(row[3]),
                occurred_at=_required_time(row[4]),
                source=_text(row[5]),
                target=_text(row[6]),
                written=(
                    (_text(row[8]), _text(row[9]), _text(row[10]), _text(row[11]))
                    if written_values and row[7] == 1
                    else None
                ),
                backup=_text(row[12]) if written_values else None,
                letter_repair=written_values and bool(row[13]),
            )
            for row in rows
        ]

    def _bulk_heads(self, limit: int) -> list[JournalHead]:
        model = BulkFileTransactionEventModel
        rows = self._newest(
            model,
            select(
                model.sequence,
                model.operation_id,
                model.parent_operation_id,
                model.transaction_kind,
                model.occurred_at,
                func.json_extract(model.payload_document, "$.member_count"),
            ),
            _COMMITTED,
            limit,
        )
        return [
            JournalHead(
                journal="bulk",
                sequence=int(sequence),
                operation_id=str(operation_id),
                parent_operation_id=_text(parent),
                transaction_kind=str(kind),
                occurred_at=_required_time(occurred_at),
                member_count=_count(member_count),
            )
            for sequence, operation_id, parent, kind, occurred_at, member_count in rows
        ]

    def whole_selections(self, heads: tuple[JournalHead, ...]) -> tuple[JournalHead, ...]:
        """Include earlier receipts of visible selections, even across a page break."""
        heads = self._rename_selections(heads)
        for journal, reader in (
            ("artwork", self._artwork_heads),
            ("recovery", self._recovery_heads),
        ):
            selections = {h.selection_id for h in heads if h.journal == journal and h.selection_id}
            if selections:
                through = min(h.sequence for h in heads if h.journal == journal)
                heads = (*heads, *reader(0, earlier=(through, json.dumps(sorted(selections)))))
        return heads

    def _rename_selections(self, heads: tuple[JournalHead, ...]) -> tuple[JournalHead, ...]:
        """Expand only selected-album previews. Whole-library runs retain per-album Undo."""
        ids = [h.operation_id for h in heads if h.transaction_kind == "filename_apply"]
        if not ids:
            return heads
        selected = list(
            self._session.scalars(
                text(
                    "SELECT preview_id FROM rename_batches WHERE preview_id IN "
                    "(SELECT preview_id FROM rename_batch_receipts WHERE route='copy' "
                    "AND operation_id IN (SELECT value FROM json_each(:ids))) "
                    "AND json_extract(header,'$.summary.selected_albums')=1"
                ),
                {"ids": json.dumps(ids)},
            )
        )
        if not selected:
            return heads
        rows = self._session.execute(
            text(
                "SELECT e.sequence,e.operation_id,e.occurred_at,"
                "json_extract(e.payload_document,'$.member_count'),r.preview_id "
                "FROM rename_batch_receipts r JOIN filename_rename_events e USING(operation_id) "
                "WHERE r.preview_id IN (SELECT value FROM json_each(:ids)) AND r.route='copy' "
                "AND e.transaction_kind='filename_apply' AND e.event_type='COMMITTED' "
                "ORDER BY e.sequence DESC"
            ),
            {"ids": json.dumps(selected)},
        )
        group = {
            op: JournalHead(
                "filename",
                seq,
                op,
                None,
                "filename_apply",
                _required_time(at),
                member_count=int(count),
                selection_id=key,
            )
            for seq, op, at, count, key in rows
        }
        return (*(h for h in heads if h.operation_id not in group), *group.values())

    def _artwork_heads(
        self, limit: int, *, earlier: tuple[int, str] | None = None
    ) -> list[JournalHead]:
        """Both paths come from one extraction: each one inflates the whole payload."""

        model = ArtworkTransactionEventModel
        statement = select(
            model.sequence,
            model.operation_id,
            model.parent_operation_id,
            model.transaction_kind,
            model.occurred_at,
            func.json_extract(
                model.payload_document, "$.source_path", "$.backup_path", "$.selection_id"
            ),
        )
        if earlier is None:
            rows = self._newest(model, statement, _COMMITTED, limit)
        else:
            through, ids = earlier
            rows = list(
                self._session.execute(
                    statement.where(
                        model.sequence < through,
                        model.event_type.in_(_COMMITTED),
                        func.json_extract(model.payload_document, "$.selection_id").in_(
                            select(func.json_each(ids).table_valued("value").c.value)
                        ),
                    ).order_by(model.sequence.desc())
                )
            )
        return [
            JournalHead(
                journal="artwork",
                sequence=int(sequence),
                operation_id=str(operation_id),
                parent_operation_id=_text(parent),
                transaction_kind=str(kind),
                occurred_at=_required_time(occurred_at),
                source=_text(source),
                backup=_text(backup),
                selection_id=_text(selection),
            )
            for sequence, operation_id, parent, kind, occurred_at, paths in rows
            for source, backup, selection in (json.loads(paths),)
        ]

    def _filename_heads(self, limit: int) -> list[JournalHead]:
        model = FilenameRenameEventModel
        rows = self._newest(
            model,
            select(
                model.sequence,
                model.operation_id,
                model.parent_operation_id,
                model.transaction_kind,
                model.occurred_at,
                func.json_extract(model.payload_document, "$.member_count"),
                func.instr(model.payload_document, _FORMAT_RENAME),
            ),
            ("COMMITTED",),
            limit,
        )
        return [
            JournalHead(
                journal="filename",
                sequence=int(sequence),
                operation_id=str(operation_id),
                parent_operation_id=_text(parent),
                transaction_kind=str(kind),
                occurred_at=_required_time(occurred_at),
                member_count=_count(members),
                format_rename=bool(format_rename),
            )
            for sequence, operation_id, parent, kind, occurred_at, members, format_rename in rows
        ]

    def _recovery_heads(
        self, limit: int, *, earlier: tuple[int, str] | None = None
    ) -> list[JournalHead]:
        model = DuplicateRecoveryEventModel
        # Folder-art quarantines are their own kind of batch (History lists them apart); Home
        # summarizes the duplicate and Library removals and their restores.
        folder_art = func.coalesce(
            func.json_extract(model.payload_document, "$.details.artifact"), literal("")
        )
        # 0.9.9: how many images one of them moved, or its Undo put back. ``blocked``: the images
        # that Undo could not put back; then the removal is not undone yet.
        images = func.coalesce(
            func.json_array_length(model.payload_document, "$.details.receipts"),
            func.json_array_length(model.payload_document, "$.details.restored_paths"),
        )
        selection = func.json_extract(model.payload_document, "$.details.selection_id")
        statement = select(
            model.sequence,
            model.operation_id,
            model.transaction_kind,
            model.occurred_at,
            func.json_extract(model.payload_document, "$.source_path"),
            func.json_extract(model.payload_document, "$.details.parent_operation_id"),
            func.json_extract(model.payload_document, "$.details.batch_operation_id"),
            # 0.9.10: the run of Duplicates or Fingerprint look-alikes that removed the copy.
            func.coalesce(
                func.json_extract(model.payload_document, "$.details.duplicate_batch_run_id"),
                func.json_extract(model.payload_document, "$.details.duplicate_run_id"),
            ),
            case((folder_art == "folder_art", literal(1)), else_=literal(0)),
            case((folder_art == "folder_art", images)),
            case(
                (
                    folder_art == "folder_art",
                    func.json_array_length(model.payload_document, "$.details.blocked"),
                )
            ),
            selection,
        )
        if earlier is None:
            rows = self._newest(model, statement, _COMPLETED, limit)
        else:
            through, ids = earlier
            rows = list(
                self._session.execute(
                    statement.where(
                        model.sequence < through,
                        model.event_type.in_(_COMPLETED),
                        selection.in_(select(func.json_each(ids).table_valued("value").c.value)),
                    ).order_by(model.sequence.desc())
                )
            )
        return [
            JournalHead(
                journal="recovery",
                selection_id=(
                    _text(selection_id)
                    if kind == "library_delete" and not is_folder_art and not copies_run
                    else None
                ),
                sequence=int(sequence),
                operation_id=str(operation_id),
                parent_operation_id=None if blocked else _text(parent),
                transaction_kind=(
                    ("folder_art_restore" if kind == "duplicate_restore" else "folder_art_remove")
                    if is_folder_art
                    else "duplicate_remove"
                    if copies_run and kind == "library_delete"
                    else str(kind)
                ),
                occurred_at=_required_time(occurred_at),
                source=_text(source),
                member_count=_count(count),
                # One removal of folder images or (0.9.10) of copies is one row, and its Undo takes
                # back that removal and nothing else.
                removal_batch=(
                    _text(batch)
                    if kind == "duplicate_remove" or (is_folder_art and kind == "library_delete")
                    else _text(copies_run)
                    if kind == "library_delete"
                    else None
                ),
            )
            for (
                sequence,
                operation_id,
                kind,
                occurred_at,
                source,
                parent,
                batch,
                copies_run,
                is_folder_art,
                count,
                blocked,
                selection_id,
            ) in rows
        ]


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _required_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    raise ValueError("A journal event has no timestamp.")


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _count(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _string_list(document: Any) -> list[str]:
    if not isinstance(document, str):
        return []
    try:
        values = json.loads(document)
    except ValueError:
        return []
    return [value for value in values if isinstance(value, str)] if isinstance(values, list) else []


__all__ = [
    "MAX_JOURNAL_HEADS",
    "HomeOverviewRepository",
    "JournalHead",
    "JournalName",
    "LibraryStatusCounts",
]
