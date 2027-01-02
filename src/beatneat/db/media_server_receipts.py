"""Read exact committed media paths for post-write server refreshes."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import batched
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Literal

from sqlalchemy import column, select, text
from sqlalchemy import table as sql_table
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import move_without_copy
from beatneat.application.artist_image_transactions import ArtistFolderPlan, artist_image_store
from beatneat.application.artwork_mutation import (
    ArtworkMutationError,
    receipt_from_committed_event,
)
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.media_fields_set import FIELDS_SET_KEY
from beatneat.application.media_fields_set import from_document as fields_from_document
from beatneat.application.metadata_mutation import MetadataMutationError, receipt_from_event
from beatneat.application.playlist_recipe_files import PlaylistFilePlan, PlaylistFileTransactions
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.filename_rename_repository import FilenameRenameEvent, FilenameRenameEventStore
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.media_repair_journal import (
    AUDIO_REPAIR_SPEC,
    MP2_CONTAINER_SPEC,
    RIFF_MP3_REPAIR_SPEC,
)
from beatneat.db.move_journal import MoveJournal
from beatneat.db.plex_repair_journal import JournalEntry, JournalSpec, RepairJournal, fold_entry
from beatneat.db.rehearsal import active_rehearsal

if TYPE_CHECKING:
    from beatneat.db.navidrome_scan_state import ScanEvent

type MediaChange = tuple[str, Literal["created", "modified", "deleted"]]
# 0.8.63: a retiring movement's (old path, new path), for programs that can point an entry at a
# file's new name (JRiver). Collected while one receipt is read (media_moves_for_operation).
type MediaMove = tuple[str, str]
_MOVES: ContextVar[list[MediaMove] | None] = ContextVar("media_server_receipt_moves", default=None)
# 0.8.64 (bus 0120): the tag fields a write recorded at commit time for each library path it
# rewrote (application/media_fields_set), collected while one receipt is read.
_FIELDS: ContextVar[dict[str, frozenset[str]] | None] = ContextVar(
    "media_server_receipt_fields", default=None
)

_OPERATION_ID = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f]")
_CONVERSION_TEMP = re.compile(r"\.convert-[0-9a-f]{32}", re.IGNORECASE)
_REMOVAL_NAMESPACES = {
    "duplicate_remove": "duplicate-recovery",
    "library_delete": "library-delete-recovery",
}
_REPAIR_SPECS = {
    spec.table: spec for spec in (AUDIO_REPAIR_SPEC, MP2_CONTAINER_SPEC, RIFF_MP3_REPAIR_SPEC)
}
_JOURNAL_KEYS = {
    "file_transaction_events": "operation_id",
    "bulk_file_transaction_events": "operation_id",
    "filename_rename_events": "operation_id",
    "album_move_events": "operation_id",
    "artwork_transaction_events": "operation_id",
    "artist_image_events": "operation_id",
    "playlist_file_events": "operation_id",
    "album_cover_file_events": "operation_id",
    "reviewed_sidecar_settlement_events": "operation_id",
    "lossless_conversion_events": "operation_id",
    "audio_repair_receipts": "operation_id",
    "duplicate_recovery_events": "operation_id",
    **{spec.table: spec.entry_column for spec in (FORMAT_CONVERSION_SPEC, *_REPAIR_SPECS.values())},
}
_ROLLED_BACK = frozenset(
    {"ABORTED", "ROLLED_BACK", "RECOVERED_ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
)


def media_changes_for_operation(
    session_factory: SessionFactory, operation_id: str
) -> tuple[MediaChange, ...]:
    """Return only journal-proven library changes for one exact operation identity."""

    if (
        not isinstance(operation_id, str)
        or _OPERATION_ID.fullmatch(operation_id) is None
        or active_rehearsal() is not None
    ):
        return ()
    try:
        with session_factory() as session:
            # SQLite's legacy transaction mode does not start a physical read transaction
            # for SELECT. Hold one snapshot across the head, parent and exact member reads.
            connection = session.connection()
            driver = connection.connection.driver_connection
            if driver is None:
                return ()
            if not driver.in_transaction:
                connection.exec_driver_sql("BEGIN")
            reader = sessionmaker(bind=connection, join_transaction_mode="rollback_only")
            table = _exact_journal(session, operation_id)
            if table == "file_transaction_events":
                return _file_changes(session, reader, operation_id)
            if table == "bulk_file_transaction_events":
                return _bulk_changes(session, reader, operation_id)
            if table == "filename_rename_events":
                return _filename_changes(session, reader, operation_id)
            if table == "album_move_events":
                return _album_changes(reader, operation_id)
            if table == "artwork_transaction_events":
                return _artwork_changes(session, reader, operation_id)
            if table == "artist_image_events":
                return _navidrome_artist_changes(reader, operation_id)
            if table == "playlist_file_events":
                return _navidrome_playlist_changes(reader, operation_id)
            if table == "lossless_conversion_events":
                return _lossless_changes(reader, operation_id)
            if table == FORMAT_CONVERSION_SPEC.table:
                return _format_changes(session, reader, operation_id)
            if table == "audio_repair_receipts":
                return _truncated_frame_changes(session, operation_id)
            if table == "duplicate_recovery_events":
                return _duplicate_recovery_changes(session, reader, operation_id)
            if table in _REPAIR_SPECS:
                return _repair_changes(session, reader, _REPAIR_SPECS[table], operation_id)
    except (
        ArtworkMutationError,
        AttributeError,
        CompanionFileError,
        FilenameRenameError,
        KeyError,
        MetadataMutationError,
        RecursionError,
        TypeError,
        ValueError,
    ):
        # Corrupt or incomplete authority offers no refresh scope.
        return ()
    return ()


def media_fields_set_for_operation(
    session_factory: SessionFactory, operation_id: str
) -> dict[str, frozenset[str]]:
    """0.8.64 (bus 0120, 0121): the tag fields the receipt's write set in each library path it
    rewrote, as the write recorded them at commit time in its own journal
    (``application/media_fields_set``). Only paths the receipt still reports as changed count.
    A path it reports without a record is **unknown**: a media server reports that change and
    never reads the file again or puts anything back. Metadata and bulk writes record what
    they set, renames and managed restores that they set none, and so does the update of a
    copy from the Sound workshop; artwork, conversions, repairs and leveling don't yet."""

    token = _FIELDS.set({})
    try:
        changes = media_changes_for_operation(session_factory, operation_id)
        found = dict(_FIELDS.get() or {})
    finally:
        _FIELDS.reset(token)
    reported = {path for path, kind in changes if kind != "deleted"}
    return {path: fields for path, fields in found.items() if path in reported}


# 0.8.64 (bus 0121): the kind of writer behind each journal, in words a media server can use
# to say why a change is unknown (a conversion's own reason).
_WRITER_OF_JOURNAL = {
    "file_transaction_events": "metadata",
    "bulk_file_transaction_events": "metadata",
    "filename_rename_events": "rename",
    "album_move_events": "rename",
    "artwork_transaction_events": "artwork",
    "lossless_conversion_events": "conversion",
    FORMAT_CONVERSION_SPEC.table: "conversion",
    "audio_repair_receipts": "repair",
    "duplicate_recovery_events": "duplicate_recovery",
    **{table: "repair" for table in _REPAIR_SPECS},
}


def media_writer_for_operation(session_factory: SessionFactory, operation_id: str) -> str | None:
    """0.8.64 (bus 0121): which kind of writer a receipt's journal is (``metadata``, ``rename``,
    ``artwork``, ``conversion``, ``repair``, ``duplicate_recovery``), or ``None``. No paths are
    read: only which journal holds the exact operation."""

    if not isinstance(operation_id, str) or _OPERATION_ID.fullmatch(operation_id) is None:
        return None
    with session_factory() as session:
        table = _exact_journal(session, operation_id)
    return None if table is None else _WRITER_OF_JOURNAL.get(table)


def media_moves_for_operation(
    session_factory: SessionFactory, operation_id: str
) -> tuple[tuple[MediaChange, ...], tuple[MediaMove, ...]]:
    """0.8.63: the receipt's changes, and which deleted and created pair is one file's move
    (old path, new path; an Undo's move goes back). Only pairs whose two changes the receipt
    still reports count."""

    token = _MOVES.set([])
    try:
        changes = media_changes_for_operation(session_factory, operation_id)
        moves = _MOVES.get() or []
    finally:
        _MOVES.reset(token)
    present = set(changes)
    return changes, tuple(
        move
        for move in dict.fromkeys(moves)
        if (move[0], "deleted") in present and (move[1], "created") in present
    )


def media_receipt_writes_covers(session_factory: SessionFactory, operation_id: str) -> bool:
    """0.8.63: whether the receipt is a cover write (an artwork transaction), so Kodi's cached
    pictures of its files are dropped."""

    if not isinstance(operation_id, str) or _OPERATION_ID.fullmatch(operation_id) is None:
        return False
    with session_factory() as session:
        journal = _exact_journal(session, operation_id)
        if journal == "file_transaction_events":
            events = FileTransactionEventStore(session_factory).load_transaction(operation_id)
            if _projected(events) and events[-1].transaction_kind in {"file_apply", "file_undo"}:
                manifest = receipt_from_event(events[-1], verify_current_files=False).manifest
                return manifest.managed_values.inbox is not None and manifest.artwork is not None
        return journal == "artwork_transaction_events"


def _exact_journal(session: Session, operation_id: str) -> str | None:
    found = None
    for table, key in _JOURNAL_KEYS.items():
        exists = session.execute(
            text(f"SELECT 1 FROM {table} WHERE {key} = :operation LIMIT 1"),  # nosec B608
            {"operation": operation_id},
        ).scalar()
        if exists is not None:
            if found is not None:
                return None
            found = table
    return found


def _active_undos(session: Session, table: str, operation_id: str) -> tuple[str, ...]:
    # Only an Undo can have a parent in these two journals (guards 0020 and 0021).
    # Spell that out so SQLite can use the partial indexes from 0056 for each member.
    # Table names and predicates come only from the fixed journal definitions.
    undo_kind = {
        "file_transaction_events": "AND event.transaction_kind = 'file_undo' ",
        "artwork_transaction_events": "AND event.transaction_kind = 'artwork_undo' ",
    }.get(table, "")
    rows = session.execute(
        text(
            f"SELECT event.operation_id, event.event_type FROM {table} event "  # nosec B608
            "WHERE event.parent_operation_id = :operation "
            f"{undo_kind}"
            f"AND event.event_index = (SELECT MAX(head.event_index) FROM {table} head "
            "WHERE head.operation_id = event.operation_id)"
        ),
        {"operation": operation_id},
    )
    return tuple(identifier for identifier, state in rows if state not in _ROLLED_BACK)


def _current_apply(
    session: Session,
    table: str,
    operation_id: str,
    parent: str | None,
    *,
    undo: bool,
    history: bool = False,
) -> str | None:
    if undo:
        if parent is None or _active_undos(session, table, parent) != (operation_id,):
            return None
        return parent
    if parent is not None or (not history and _active_undos(session, table, operation_id)):
        return None
    return operation_id


def _projected(events: Sequence[FileTransactionEvent | ArtworkTransactionEvent]) -> bool:
    return (
        len(events) >= 3
        and events[0].event_type == "INTENT_RECORDED"
        and events[-2].event_type == "PROJECTION_UPDATED"
        and events[-1].event_type == "COMMITTED"
        and events[-2].payload == events[-1].payload
    )


def _file_changes(
    session: Session,
    reader: SessionFactory,
    operation_id: str,
    *,
    expected_manifest: str | None = None,
    expected_parent: str | None = None,
    history: bool = False,
) -> tuple[MediaChange, ...]:
    store = FileTransactionEventStore(reader)
    events = store.load_transaction(operation_id)
    if not _projected(events):
        return ()
    head = events[-1]
    undo = head.transaction_kind == "file_undo"
    if expected_manifest is not None and head.parent_operation_id != expected_parent:
        return ()
    apply_id = _current_apply(
        session,
        "file_transaction_events",
        operation_id,
        head.parent_operation_id,
        undo=undo,
        history=history,
    )
    if apply_id is None:
        return ()
    apply_events = store.load_transaction(apply_id) if undo else events
    if not _projected(apply_events) or apply_events[-1].transaction_kind != "file_apply":
        return ()
    receipt = receipt_from_event(apply_events[-1], verify_current_files=False)
    manifest = receipt.manifest
    protected = (str(manifest.backup_path.parent.parent), str(manifest.staging_path))
    source = _media_path(str(receipt.source_path), protected)
    target = _media_path(str(receipt.target_path), protected)
    if (
        source != str(manifest.source.path)
        or target != str(manifest.target_path)
        or receipt.backup_path != manifest.backup_path
        or receipt.before != manifest.source
        or (expected_manifest is not None and manifest.manifest_id != expected_manifest)
    ):
        return ()
    if undo:
        restored = receipt_from_event(head, verify_current_files=False)
        if (
            restored.manifest != manifest
            or restored.source_path != receipt.source_path
            or restored.target_path != receipt.target_path
            or restored.backup_path != receipt.backup_path
            or (restored.before.size_bytes, restored.before.sha256_hex)
            != (receipt.after.size_bytes, receipt.after.sha256_hex)
            or (restored.after.size_bytes, restored.after.sha256_hex)
            != (receipt.before.size_bytes, receipt.before.sha256_hex)
        ):
            return ()

    changes: list[MediaChange] = (
        list(_movement(source, target, True, undo))
        if manifest.requires_source_removal
        else [(source if undo else target, "modified")]
    )
    collected = _FIELDS.get()
    fields = fields_from_document(head.payload.get(FIELDS_SET_KEY))
    if collected is not None and fields is not None:
        # The file this transaction wrote: the target, or the source an Undo restored.
        collected[source if undo else target] = fields
    for companion in manifest.companions:
        old = _media_path(str(companion.source.path), protected)
        new = _media_path(str(companion.target_path), protected)
        changes.extend(_movement(old, new, not companion.copy, undo))
    return _distinct(changes)


def _bulk_changes(
    session: Session, reader: SessionFactory, operation_id: str
) -> tuple[MediaChange, ...]:
    store = BulkFileTransactionEventStore(reader)
    events = store.load_transaction(operation_id)
    if not events or events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
        return ()
    head = events[-1]
    undo = head.transaction_kind == "bulk_file_undo"
    apply_id = _current_apply(
        session, "bulk_file_transaction_events", operation_id, head.parent_operation_id, undo=undo
    )
    if apply_id is None:
        return ()
    apply_events = store.load_transaction(apply_id) if undo else events
    if (
        not apply_events
        or apply_events[-1].transaction_kind != "bulk_file_apply"
        or apply_events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
    ):
        return ()
    originals = _id_list(head.payload.get("member_operation_ids"), _OPERATION_ID)
    manifests = _id_list(head.payload.get("manifest_ids"), _SHA256)
    if (
        len(originals) != len(manifests)
        or head.payload.get("member_count") != len(originals)
        or any(
            head.payload.get(name) != apply_events[-1].payload.get(name)
            for name in ("plan_id", "member_count", "member_operation_ids", "manifest_ids")
        )
    ):
        return ()
    children = (
        _id_list(head.payload.get("undo_operation_ids"), _OPERATION_ID) if undo else originals
    )
    finished = _finished_members(events, originals, children)
    if len(children) != len(originals) or finished is None:
        return ()
    children = finished

    changes: list[MediaChange] = []
    for original, child, manifest in zip(originals, children, manifests, strict=True):
        member_changes = _file_changes(
            session,
            reader,
            child,
            expected_manifest=manifest,
            expected_parent=original if undo else None,
        )
        if not member_changes:
            return ()
        changes.extend(member_changes)
    return _distinct(changes)


def _id_list(value: object, pattern: re.Pattern[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not 2 <= len(value) <= 256:
        raise ValueError("The bulk receipt membership is invalid.")
    values = tuple(value)
    if any(not isinstance(item, str) or pattern.fullmatch(item) is None for item in values):
        raise ValueError("The bulk receipt has an invalid child identity.")
    if len(set(values)) != len(values):
        raise ValueError("The bulk receipt repeats a child.")
    return values


def _finished_members(
    events: Sequence[BulkFileTransactionEvent], originals: Sequence[str], children: Sequence[str]
) -> tuple[str, ...] | None:
    """Each member's finished operation, in the members' order.

    A song's Undo may have closed without writing it. The recovery then starts another Undo, and
    that one is in the member's own event (0.8.67).
    """
    head = events[-1]
    intent = events[0]
    undo = head.transaction_kind == "bulk_file_undo"
    member_event = "MEMBER_UNDONE" if undo else "MEMBER_COMMITTED"
    keys = ["plan_id", "member_count", "manifest_ids", "member_operation_ids"]
    if undo:
        keys.append("undo_operation_ids")
    if intent.event_type != "INTENT_RECORDED" or any(
        intent.payload.get(key) != head.payload.get(key) for key in keys
    ):
        return None
    seen: dict[int, str] = {}
    for event in events[1:-1]:
        index = event.payload.get("member_index")
        if (
            event.event_type != member_event
            or type(index) is not int
            or not 0 <= index < len(originals)
            or index in seen
            or event.payload.get("member_operation_id") != originals[index]
            or any(event.payload.get(key) != head.payload.get(key) for key in keys)
        ):
            return None
        child = event.payload.get("undo_operation_id") if undo else children[index]
        if not isinstance(child, str) or _OPERATION_ID.fullmatch(child) is None:
            return None
        seen[index] = child
    if len(seen) != len(originals) or len(set(seen.values())) != len(seen):
        return None
    return tuple(seen[index] for index in range(len(originals)))


def _filename_changes(
    session: Session, reader: SessionFactory, operation_id: str, *, history: bool = False
) -> tuple[MediaChange, ...]:
    store = FilenameRenameEventStore(reader)
    events = store.load_transaction(operation_id)
    if not events or events[-1].event_type != "COMMITTED":
        return ()
    head = events[-1]
    undo = head.transaction_kind == "filename_undo"
    parent = head.parent_operation_id
    if undo:
        if parent is None or _active_undos(session, "filename_rename_events", parent) != (
            operation_id,
        ):
            return ()
    elif parent is not None or (
        not history and _active_undos(session, "filename_rename_events", operation_id)
    ):
        return ()

    apply_id = parent if undo and parent is not None else operation_id
    apply_events = store.load_transaction(apply_id) if undo else events
    if (
        not apply_events
        or apply_events[-1].transaction_kind != "filename_apply"
        or apply_events[-1].event_type != "COMMITTED"
        or apply_events[-1].payload != head.payload
    ):
        return ()
    receipt = FilenameRenameService(reader).committed_receipt(apply_id)
    count = len(receipt.plan.members)
    if not _filename_members_finished(apply_events, count, "MEMBER_COMMITTED") or (
        undo and not _filename_members_finished(events, count, "MEMBER_RESTORED")
    ):
        return ()

    protected = (str(receipt.plan.backup_root),)
    changes: list[MediaChange] = []
    collected = _FIELDS.get()
    fields = fields_from_document(head.payload.get(FIELDS_SET_KEY))
    for member in receipt.plan.members:
        source = _media_path(str(member.source.path), protected)
        target = _media_path(str(member.target_path), protected)
        changes.extend(_movement(source, target, True, undo))
        if collected is not None and fields is not None:
            collected[source if undo else target] = fields
        for companion in member.companions:
            source = _media_path(str(companion.source.path), protected)
            target = _media_path(str(companion.target_path), protected)
            changes.extend(_movement(source, target, not companion.copy, undo))
    return _distinct(changes)


def _committed_album(store: MoveJournal, operation: str) -> move_without_copy._Journaled:
    """Verify stored evidence without opening, hashing or testing a live file."""
    stored = store.load(operation)
    if (
        stored is None
        or len(stored.events) != stored.member_count + 2
        or stored.events[0].phase != "INTENT"
        or stored.last.phase != "COMMITTED"
        or stored.ordinals("MEMBER_MOVED") != frozenset(range(stored.member_count))
        or stored.kind != stored.document["kind"]
    ):
        raise ValueError("The album move has no complete commit.")
    checked = move_without_copy._decode(stored)
    plan = checked.plan
    if (
        plan.run_id != stored.run_id
        or plan.album_key != stored.album_key
        or not plan.library_root.is_absolute()
        or any(
            str(member.source) == str(member.target)
            or not member.source.is_relative_to(plan.library_root)
            or not member.target.is_relative_to(plan.library_root)
            or member.identity.sha256_hex not in ("", checked.hashes[member.ordinal])
            for member in plan.members
        )
    ):
        raise ValueError("The album receipt does not match the stored move.")
    return checked


def _album_changes(
    reader: SessionFactory, operation: str, *, through: int | None = None
) -> tuple[MediaChange, ...]:
    """Use the actual direction in each plan. A scan also sees superseded commits."""
    store = MoveJournal(reader)
    checked = _committed_album(store, operation)
    if through is not None and checked.stored.last.sequence != through:
        return ()
    parent = checked.stored.parent_operation_id
    if checked.stored.kind == "undo":
        if parent is None:
            return ()
        original = _committed_album(store, parent)
        if (
            original.stored.kind != "move"
            or checked.plan.album_key != original.plan.album_key
            or str(checked.plan.library_root) != str(original.plan.library_root)
            or len(checked.plan.members) != len(original.plan.members)
        ):
            return ()
        # The move can change the object's change time. Undo binds the actual
        # digest from the intent and reverses both the order and the paths.
        for new, old in zip(checked.plan.members, reversed(original.plan.members), strict=True):
            identity = replace(
                old.identity,
                changed_ns=new.identity.changed_ns,
                sha256_hex=original.hashes[old.ordinal],
            )
            if (
                new.kind != old.kind
                or str(new.source) != str(old.target)
                or str(new.target) != str(old.source)
                or new.identity != identity
            ):
                return ()
    elif parent is not None or (
        through is None and any(phase != "ROLLED_BACK" for _, phase in store.children(operation))
    ):
        return ()
    changes: list[MediaChange] = []
    fields = _FIELDS.get()
    for member in checked.plan.members:
        source = _media_path(str(member.source))
        target = _media_path(str(member.target))
        changes.extend(_movement(source, target, True, False))
        if fields is not None:
            fields[target] = frozenset()
    return _distinct(changes)


def _filename_members_finished(
    events: Sequence[FilenameRenameEvent], count: int, member_event: str
) -> bool:
    head = events[-1]
    if events[0].event_type != "INTENT_RECORDED" or events[0].payload != head.payload:
        return False
    indexes: set[int] = set()
    for event in events[1:-1]:
        index = event.payload.get("member_index")
        if (
            event.event_type != member_event
            or type(index) is not int
            or index in indexes
            or {key: value for key, value in event.payload.items() if key != "member_index"}
            != head.payload
        ):
            return False
        indexes.add(index)
    return indexes == set(range(count))


def _artwork_changes(
    session: Session, reader: SessionFactory, operation_id: str, *, history: bool = False
) -> tuple[MediaChange, ...]:
    store = ArtworkTransactionEventStore(reader)
    events = store.list_events(operation_id)
    if not _projected(events):
        return ()
    head = events[-1]
    undo = head.transaction_kind == "artwork_undo"
    parent = _current_apply(
        session,
        "artwork_transaction_events",
        operation_id,
        head.parent_operation_id,
        undo=undo,
        history=history,
    )
    if parent is None:
        return ()
    apply_events = store.list_events(parent) if undo else events
    if not _projected(apply_events):
        return ()
    applied = receipt_from_committed_event(apply_events[-1], verify_current_files=False)
    original = head.payload.get("source_path")
    protected = (
        str(applied.backup_path.parent.parent),
        _media_path(head.payload.get("staged_path")),
    )
    source = _media_path(original, protected)
    if source != str(applied.source_path):
        return ()
    if undo:
        before, after = head.payload.get("before"), head.payload.get("after")
        if (
            not isinstance(before, dict)
            or not isinstance(after, dict)
            or (before.get("size_bytes"), before.get("sha256"))
            != (applied.after.size_bytes, applied.after.sha256)
            or (after.get("size_bytes"), after.get("sha256"))
            != (applied.before.size_bytes, applied.before.sha256)
        ):
            return ()
    return ((source, "modified"),)


def _navidrome_artist_changes(
    reader: SessionFactory, operation_id: str, *, through: int | None = None
) -> tuple[MediaChange, ...]:
    events = artist_image_store(reader).transaction(operation_id)
    if through is not None:
        events = tuple(e for e in events if e.sequence <= through)
    if (
        not events
        or events[-1].phase not in {"COMMITTED", "UNDONE"}
        or not events[0].target_key.startswith("folder:")
    ):
        return ()
    plan = ArtistFolderPlan.deserialize(events[0].plan_document)
    # Both destinations use a shared artist file that Navidrome may need to rescan.
    if plan.destination not in {"navidrome", "kodi"}:
        return ()
    path = _media_path(str(plan.target), (str(plan.backup_root),))
    if plan.existing is not None:
        return ((path, "modified"),)
    return ((path, "deleted" if events[-1].phase == "UNDONE" else "created"),)


def _navidrome_playlist_changes(
    reader: SessionFactory, operation_id: str, *, through: int | None = None
) -> tuple[MediaChange, ...]:
    events = PlaylistFileTransactions(reader).store.transaction(operation_id)
    if through is not None:
        events = tuple(e for e in events if e.sequence <= through)
    if not events or events[-1].phase not in {"COMMITTED", "UNDONE"}:
        return ()
    plan = PlaylistFilePlan.deserialize(events[0].plan_document)
    path = _media_path(str(plan.target), (str(plan.backup_root),))
    if plan.existing is not None:
        return ((path, "modified"),)
    return ((path, "deleted" if events[-1].phase == "UNDONE" else "created"),)


def _scan_sidecar_changes(reader: SessionFactory, event: ScanEvent) -> tuple[MediaChange, ...]:
    """Follow the exact journal head at the scan boundary, even after a later Undo."""
    if event.journal == "album_cover_file_events":
        from beatneat.application.album_cover_plan import AlbumCoverPlan
        from beatneat.application.album_cover_transactions import album_cover_store

        entries = album_cover_store(reader).transaction(event.operation_id)
        cover = next((entry for entry in entries if entry.sequence == event.sequence), None)
        if (
            cover is None
            or cover.phase != event.event_type
            or cover.phase not in {"COMMITTED", "UNDONE"}
        ):
            return ()
        album = AlbumCoverPlan.deserialize(cover.plan_document)
        if album.target_key != cover.target_key:
            return ()
        path = _media_path(str(album.target), (str(album.backup_root),))
        before, after = album.existing is not None, True
    else:
        from beatneat.application.sidecar_settlements import SidecarSettlements

        runner = SidecarSettlements(reader)
        events = runner.store.transaction(event.operation_id)
        result = next((entry for entry in events if entry.sequence == event.sequence), None)
        if (
            result is None
            or result.phase != event.event_type
            or result.phase not in {"SETTLED", "UNDONE"}
        ):
            return ()
        parent = runner.parent_plan(result)
        path = _media_path(str(parent.target), (str(parent.backup_root),))
        choice = result.plan
        before, after = choice["current"] is not None, choice["earlier"] is not None
    if event.event_type == "UNDONE":
        before, after = after, before
    if not before and not after:
        return ()
    return ((path, "modified" if before and after else "created" if after else "deleted"),)


def _lossless_changes(
    reader: SessionFactory, operation_id: str, *, through: int | None = None
) -> tuple[MediaChange, ...]:
    events = LosslessConversionEventStore(reader).events(operation_id)
    if through is not None:
        events = tuple(e for e in events if e.sequence <= through)
    if not events or events[-1].event_type not in {"COMPLETED", "UNDONE"}:
        return ()
    started = events[0]
    complete = next((event for event in events if event.event_type == "COMPLETED"), None)
    promoted = next((event for event in events if event.event_type == "PROMOTED"), None)
    if started.event_type != "STARTED" or complete is None or promoted is None:
        return ()
    result = complete.details
    retires = result.get("original_replaced")
    registration = result.get("registration")
    if (
        result.get("outcome") != "converted"
        or type(retires) is not bool
        or not isinstance(registration, dict)
        or registration.get("status") not in {"registered", "not_inventoried"}
        or not _byte_proof(promoted.details, "flac_size_bytes", "flac_sha256")
        or not _same_proof(result, promoted.details, "flac_size_bytes", "flac_sha256")
        or result.get("target_path") != started.details.get("target_path")
    ):
        return ()
    recovered = next((event for event in events if event.event_type == "ORIGINAL_RECOVERED"), None)
    if (recovered is not None) != retires or (
        recovered is not None
        and (
            not isinstance(result.get("original_recovery_path"), str)
            or recovered.details.get("recovery_path") != result.get("original_recovery_path")
        )
    ):
        return ()
    undo = events[-1].event_type == "UNDONE"
    if undo and retires and not any(event.event_type == "ORIGINAL_RESTORED" for event in events):
        return ()

    protected = tuple(
        _media_path(value)
        for value in (
            started.details.get("recovery_directory"),
            started.details.get("staging_path"),
            started.details.get("encode_path"),
            result.get("original_recovery_path"),
        )
        if value is not None
    )
    source = _media_path(started.source_path, protected)
    target = _media_path(result.get("target_path"), protected)
    if _path_shape(source).suffix.casefold() not in {".wav", ".shn"} or _path_shape(
        source
    ).with_suffix(".flac") != _path_shape(target):
        return ()
    return _movement(source, target, retires, undo)


def _entry_at(
    reader: SessionFactory, spec: JournalSpec, operation_id: str, through: int | None
) -> JournalEntry | None:
    journal = RepairJournal(reader, spec)
    if through is None:
        return journal.entry(operation_id)
    events = tuple(e for e in journal.events(operation_id) if e.sequence <= through)
    return fold_entry(events) if events and events[-1].sequence == through else None


def _format_changes(
    session: Session, reader: SessionFactory, operation_id: str, *, through: int | None = None
) -> tuple[MediaChange, ...]:
    spec = FORMAT_CONVERSION_SPEC
    entry = _entry_at(reader, spec, operation_id, through)
    if entry is None or entry.state not in {"COMMITTED", "UNDONE"}:
        return ()
    outcome = entry.outcome
    if entry.started.get("write_kind") is not None:
        owners = _leveling_owners(session, entry.run_id, operation_id)
        if owners and (len(owners) != 1 or owners[0][0] != "complete"):
            # A verified batch compensation restored the old date. It still
            # needs a scan, but the conversion cannot be sent as a live write.
            if through is None or len(owners) != 1 or owners[0][0] != "aborted":
                return ()
            compensation = _event_details(session, spec, operation_id, "UNDONE")
            if compensation != {
                **_event_details(session, spec, operation_id, "COMMITTED"),
                "leveling_album_compensation": owners[0][1],
            }:
                return ()
            outcome = {k: v for k, v in outcome.items() if k != "leveling_album_compensation"}
    # 0.9.9: a conversion that a later start finished was staged twice, with the same proof.
    staged = _event_details(session, spec, operation_id, "STAGED", again=True)
    committed = _event_details(session, spec, operation_id, "COMMITTED")
    return _verified_format_changes(entry, staged, committed, outcome)


def active_format_changes(session: Session, cutoff: datetime) -> Iterator[tuple[str, datetime]]:
    """Read live conversion and leveling receipts together in Home's read snapshot."""
    if active_rehearsal() is not None:
        return
    # As in _exact_journal, reject an ID shared with any other journal.
    unique = " AND ".join(
        f"NOT EXISTS (SELECT 1 FROM {table} WHERE {key} = c.conversion_id)"  # nosec B608
        for table, key in _JOURNAL_KEYS.items()
        if table != FORMAT_CONVERSION_SPEC.table
    )
    ids = session.scalars(
        text(
            "SELECT c.conversion_id FROM format_conversion_events c "  # nosec B608
            "WHERE c.event_type = 'COMMITTED' AND julianday(c.occurred_at) >= julianday(:cutoff) "
            "AND NOT EXISTS (SELECT 1 FROM format_conversion_events u "
            "WHERE u.conversion_id = c.conversion_id AND u.event_type = 'UNDONE') "
            f"AND {unique}"
        ),
        {"cutoff": cutoff.isoformat()},
    )
    reader = sessionmaker(bind=session.connection(), join_transaction_mode="rollback_only")
    journal = RepairJournal(reader, FORMAT_CONVERSION_SPEC)
    for batch in batched((op for op in ids if _OPERATION_ID.fullmatch(op)), 500):
        entries = journal.entries(batch)
        proofs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for op, kind, payload in session.execute(
            text(
                "SELECT conversion_id, event_type, payload_document FROM format_conversion_events "
                "WHERE conversion_id IN (SELECT value FROM json_each(:ids)) "
                "AND event_type IN ('STAGED', 'COMMITTED')"
            ),
            {"ids": json.dumps(batch)},
        ):
            proofs[op, kind].append(payload)
        owners: dict[tuple[str, str], list[str]] = defaultdict(list)
        for run, op, state in session.execute(
            text(
                "SELECT b.run_id, m.value, b.state FROM audio_leveling_album_batches b "
                "CROSS JOIN json_each(b.operation_ids) m "
                "WHERE b.run_id IN (SELECT value FROM json_each(:runs))"
            ),
            {"runs": json.dumps([entry.run_id for entry in entries])},
        ):
            owners[run, op].append(state)
        for entry in entries:
            op = entry.entry_id
            if entry.state != "COMMITTED":
                continue
            if entry.started.get("write_kind") is not None and owners[entry.run_id, op] not in (
                [],
                ["complete"],
            ):
                continue
            try:
                changes = _verified_format_changes(
                    entry,
                    _matching_details(proofs[op, "STAGED"], again=True),
                    _matching_details(proofs[op, "COMMITTED"]),
                    entry.outcome,
                )
            except (AttributeError, KeyError, RecursionError, TypeError, ValueError):
                continue
            for path, action in changes:
                if action in {"created", "modified"}:
                    yield path, entry.updated_at


def _verified_format_changes(
    entry: JournalEntry,
    staged: dict[str, object],
    committed: dict[str, object],
    outcome: dict[str, object],
) -> tuple[MediaChange, ...]:
    operation_id = entry.entry_id
    original = entry.started.get("source_bytes")
    retires = entry.started.get("retire_source")
    write_kind = entry.started.get("write_kind")
    if write_kind is not None and (write_kind != "audio_leveling" or retires is not True):
        return ()
    if (
        not isinstance(original, dict)
        or not _byte_proof(original, "size", "sha256")
        or not _byte_proof(staged, "size", "sha256")
        or staged != committed
        or not _is_that_file(outcome, committed)
        or type(retires) is not bool
    ):
        return ()
    recovery_root = _media_path(entry.started.get("recovery_root"))
    source = _media_path(entry.scope, (recovery_root,))
    # In-place writes name the same file twice under the same recovery exclusion.
    destination = entry.started.get("target")
    target = (
        source
        if type(destination) is str and destination == source
        else _media_path(destination, (recovery_root,))
    )
    backup = _media_path(entry.started.get("backup"))
    expected = (
        _path_shape(recovery_root)
        / "format-conversion-recovery"
        / operation_id
        / f"original{_path_shape(source).suffix}"
    )
    if _path_shape(backup) != expected:
        return ()

    undo = entry.state == "UNDONE"
    changes = list(_movement(source, target, retires, undo))
    # 0.9.11: a copy that took over a correction of its original says which fields that were.
    follows, collected = entry.started.get("copy_tags"), _FIELDS.get()
    if follows is not None and source == target and collected is not None:
        fields = fields_from_document(
            follows.get(FIELDS_SET_KEY) if isinstance(follows, dict) else None
        )
        if fields is not None:
            collected[target] = fields
    companions = outcome.get("companions", [])
    if not isinstance(companions, list):
        return ()
    for companion in companions:
        if not isinstance(companion, dict) or not _byte_proof(companion, "size", "sha256"):
            return ()
        path = _media_path(companion.get("target"), (recovery_root,))
        if _path_shape(path).parent != _path_shape(target).parent:
            return ()
        changes.append((path, "deleted" if undo else "created"))
    return _distinct(changes)


def _is_that_file(outcome: dict[str, object], committed: dict[str, object]) -> bool:
    """Whether the last step names the file that was put in place. 0.9.11: the Undo of a copy that
    took over a correction since names the file as BeatNeat left it then."""

    if not isinstance(outcome.get("followed"), str):
        return outcome == committed
    own = {"size", "sha256", "modified_time_ns", "device", "inode", "followed"}
    return _byte_proof(outcome, "size", "sha256") and all(
        outcome.get(key) == committed.get(key) for key in (outcome.keys() | committed.keys()) - own
    )


def _leveling_owners(
    session: Session, run_id: str, operation_id: str
) -> tuple[tuple[str, str], ...]:
    # An ungrouped track has no owner. An album's first member is also its album ID.
    rows = session.execute(
        text(
            "SELECT batch.state, batch.album_id FROM audio_leveling_album_batches batch "
            "CROSS JOIN json_each(batch.operation_ids) member "
            "WHERE batch.run_id = :run AND member.value = :operation LIMIT 2"
        ),
        {"run": run_id, "operation": operation_id},
    )
    return tuple((row[0], row[1]) for row in rows)


def _repair_changes(
    session: Session,
    reader: SessionFactory,
    spec: JournalSpec,
    operation_id: str,
    *,
    through: int | None = None,
) -> tuple[MediaChange, ...]:
    entry = _entry_at(reader, spec, operation_id, through)
    if entry is None:
        return ()
    forward = "CONVERTED" if spec == MP2_CONTAINER_SPEC else "REPAIRED"
    if entry.state not in {forward, "UNDONE", "RENAMED"}:
        return ()
    renamed = (
        _event_details(session, spec, operation_id, "RENAMED") if spec == MP2_CONTAINER_SPEC else {}
    )
    if renamed:
        return _mp2_rename_changes(
            session,
            reader,
            entry.scope,
            renamed,
            entry.state,
            entry.outcome,
            history=through is not None,
        )
    if entry.state == "RENAMED":
        return ()
    proof = _event_details(session, spec, operation_id, forward)
    previous = entry.started.get("sha256")
    if (
        not _byte_proof(entry.started, "size_bytes", "sha256")
        or not _byte_proof(proof, "size_bytes", "sha256")
        or proof.get("original_sha256") != previous
        or not _repair_projected(spec, proof.get("registration"))
    ):
        return ()
    recovery = _media_path(proof.get("recovery_path"))
    source = _media_path(entry.scope, (recovery,))
    if entry.state == "UNDONE" and (
        entry.outcome.get("restored_path") != source
        or entry.outcome.get("restored_sha256") != previous
        or entry.outcome.get("already_original") is True
        or (
            spec == AUDIO_REPAIR_SPEC
            and not _repair_projected(spec, entry.outcome.get("registration"))
        )
    ):
        return ()
    return ((source, "modified"),)


def _repair_projected(spec: JournalSpec, value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if spec == AUDIO_REPAIR_SPEC:
        return value.get("inventory") in {"projected", "not_in_inventory", "kept"}
    return value.get("scan") == "done"


def _mp2_rename_changes(
    session: Session,
    reader: SessionFactory,
    source: str,
    renamed: dict[str, object],
    state: str,
    outcome: dict[str, object],
    *,
    history: bool = False,
) -> tuple[MediaChange, ...]:
    old = _media_path(source)
    new = _media_path(renamed.get("target"))
    parent = renamed.get("filename_operation_id")
    undo = state == "UNDONE"
    identifier = outcome.get("filename_undo") if undo else parent
    if not isinstance(identifier, str) or not isinstance(parent, str):
        return ()
    if undo:
        child = FilenameRenameEventStore(reader).load_transaction(identifier)
        if not child or child[-1].parent_operation_id != parent:
            return ()
    changes = _filename_changes(session, reader, identifier, history=history)
    return changes if changes[:2] == _movement(old, new, True, undo) else ()


def _truncated_frame_changes(session: Session, operation_id: str) -> tuple[MediaChange, ...]:
    receipt = AudioRepairRepository(session).get(operation_id)
    if receipt is None or (
        receipt.state != "done"  # 0.8.64: a pending or rolled-back trim proves no change
        or receipt.repair_kind != "truncated_final_frame"
        or receipt.before_size - receipt.after_size != receipt.removed_bytes
        or receipt.after_size <= 0
        or receipt.removed_bytes <= 0
        or _SHA256.fullmatch(receipt.before_sha256) is None
        or _SHA256.fullmatch(receipt.after_sha256) is None
    ):
        return ()
    protected = (str(receipt.backup_path),) if receipt.backup_path is not None else ()
    return ((_media_path(str(receipt.path), protected), "modified"),)


def _duplicate_recovery_changes(
    session: Session, reader: SessionFactory, operation_id: str, *, history: bool = False
) -> tuple[MediaChange, ...]:
    store = DuplicateRecoveryEventStore(reader)
    events = _completed_recovery(store, operation_id)
    if events is None:
        return ()
    started, head = events
    source = _media_path(head.payload.get("source_path"))
    source_parts = {part.casefold() for part in _path_shape(source).parts}
    if source_parts.intersection(_REMOVAL_NAMESPACES.values()) or (
        not history and _recovery_path_changed(session, source, head.sequence)
    ):
        return ()
    if history and head.transaction_kind == "library_delete":
        before, after = started.payload.get("details"), head.payload.get("details")
        if (
            isinstance(before, dict)
            and isinstance(after, dict)
            and before.get("artifact") == after.get("artifact") == "companion_file"
        ):
            if (
                source == after.get("path") == before.get("path")
                and before.get("sha256") == after.get("sha256") == after.get("recovery_sha256")
                and before.get("size_bytes") == after.get("size_bytes")
                and _byte_proof(after, "size_bytes", "sha256")
            ):
                return ((source, "deleted"),)
            return ()
    if head.transaction_kind != "duplicate_restore":
        return ((source, "deleted"),) if _removal_destination(events, source) else ()

    details = head.payload.get("details")
    # Since 0.9.2 the first entry names the same removal, so that a stop can be settled.
    if started.payload.get("details") not in (None, details) or not isinstance(details, dict):
        return ()
    parent = details.get("parent_operation_id")
    if (
        set(details) != {"parent_operation_id"}
        or not isinstance(parent, str)
        or _OPERATION_ID.fullmatch(parent) is None
        or _exact_journal(session, parent) != "duplicate_recovery_events"
    ):
        return ()
    removal = _completed_recovery(store, parent)
    if (
        removal is None
        or removal[1].sequence >= started.sequence
        or removal[1].payload.get("source_path") != source
        or _removal_destination(removal, source) != "managed_recovery"
        or _recovery_path_changed(session, source, removal[1].sequence, before=started.sequence)
    ):
        return ()
    collected = _FIELDS.get()
    fields = fields_from_document(head.payload.get(FIELDS_SET_KEY))
    if collected is not None and fields is not None:
        collected[source] = fields
    return ((source, "created"),)


def _completed_recovery(
    store: DuplicateRecoveryEventStore, operation_id: str
) -> tuple[DuplicateRecoveryEvent, DuplicateRecoveryEvent] | None:
    events = store.load_operation(operation_id)
    if len(events) != 2:
        return None
    started, head = events
    if (
        started.event_type != "STARTED"
        or started.event_index != 1
        or head.event_type != "COMPLETED"
        or head.event_index != 2
        or started.transaction_kind != head.transaction_kind
        or started.sequence >= head.sequence
        or started.payload.get("source_path") != head.payload.get("source_path")
    ):
        return None
    return started, head


def _removal_destination(
    events: tuple[DuplicateRecoveryEvent, DuplicateRecoveryEvent], source: str
) -> Literal["windows_recycle_bin", "managed_recovery"] | None:
    started, head = events
    namespace = _REMOVAL_NAMESPACES.get(head.transaction_kind)
    if namespace is None:
        return None
    for event in (started, head):
        metadata = event.payload.get("details")
        if metadata is not None and (
            not isinstance(metadata, dict) or {"artifact", "reconciled"} & metadata.keys()
        ):
            return None
    details = head.payload.get("details")
    if not isinstance(details, dict) or details.get("path") != source:
        return None
    size = details.get("size_bytes")
    group_members = details.get("remaining_group_members")
    if (
        type(size) is not int
        or size < 0
        or (
            head.transaction_kind == "duplicate_remove"
            and (type(group_members) is not int or group_members < 1)
        )
    ):
        return None
    destination = details.get("destination")
    recovery_path, digest = details.get("recovery_path"), details.get("recovery_sha256")
    if destination == "windows_recycle_bin":
        return "windows_recycle_bin" if recovery_path is None and digest is None else None
    if (
        destination != "managed_recovery"
        or not isinstance(digest, str)
        or _SHA256.fullmatch(digest) is None
    ):
        return None
    backup = _path_shape(_media_path(recovery_path))
    if (
        backup.name != _path_shape(source).name
        or _OPERATION_ID.fullmatch(backup.parent.name) is None
        or backup.parent.parent.name != namespace
    ):
        return None
    return "managed_recovery"


def _recovery_path_changed(
    session: Session, source: str, after: int, *, before: int | None = None
) -> bool:
    # An ordinary restore does not identify its parent until the terminal event.
    # A newer intent can already have changed the file even if it has no completed receipt.
    return (
        session.execute(
            text(
                "SELECT 1 FROM duplicate_recovery_events "
                "WHERE transaction_kind IN "
                "('duplicate_remove', 'library_delete', 'duplicate_restore') "
                "AND event_type IN ('STARTED', 'COMPLETED') "
                "AND json_extract(payload_document, '$.source_path') = :source "
                "AND sequence > :after AND (:before IS NULL OR sequence < :before) LIMIT 1"
            ),
            {"source": source, "after": after, "before": before},
        ).scalar()
        is not None
    )


def _event_details(
    session: Session,
    spec: JournalSpec,
    operation_id: str,
    event_type: str,
    *,
    again: bool = False,
) -> dict[str, object]:
    rows = (
        session.execute(
            text(
                f"SELECT payload_document FROM {spec.table} "  # nosec B608
                f"WHERE {spec.entry_column} = :operation AND event_type = :event_type LIMIT 2"
            ),
            {"operation": operation_id, "event_type": event_type},
        )
        .scalars()
        .all()
    )
    return _matching_details(rows, again=again)


def _matching_details(rows: Sequence[str], *, again: bool = False) -> dict[str, object]:
    if len(rows) != 1 and not (again and rows):
        return {}
    documents = [json.loads(row) for row in rows]
    found = [row.get("details") if isinstance(row, dict) else None for row in documents]
    details = found[0]
    if not isinstance(details, dict) or any(other != details for other in found):
        return {}
    return details


def _same_proof(
    left: dict[str, object], right: dict[str, object], size_key: str, hash_key: str
) -> bool:
    return (left.get(size_key), left.get(hash_key)) == (right.get(size_key), right.get(hash_key))


def _byte_proof(evidence: dict[str, object], size_key: str, hash_key: str) -> bool:
    size, digest = evidence.get(size_key), evidence.get(hash_key)
    return (
        type(size) is int
        and size > 0
        and isinstance(digest, str)
        and _SHA256.fullmatch(digest) is not None
    )


def _path_shape(value: str) -> PurePath:
    windows = PureWindowsPath(value)
    return windows if windows.is_absolute() else PurePosixPath(value)


def _media_path(value: object, protected: Sequence[str] = ()) -> str:
    if not isinstance(value, str) or not value or _CONTROL_CHARACTER.search(value):
        raise ValueError("The receipt has an invalid media path.")
    path = _path_shape(value)
    if (
        not path.is_absolute()
        or len(path.parts) < 2
        or ".." in path.parts
        or path.anchor.startswith(("\\\\?\\", "\\\\.\\"))
        or any(
            part.casefold() in {"$recycle.bin", "recycler", ".trash", ".trashes"}
            or _CONVERSION_TEMP.fullmatch(part)
            for part in path.parts
        )
        or any(path.is_relative_to(_path_shape(root)) for root in protected)
    ):
        raise ValueError("The receipt path is outside the supported media scope.")
    return value


def _movement(source: str, target: str, retires: bool, undo: bool) -> tuple[MediaChange, ...]:
    collector = _MOVES.get()
    if collector is not None and retires and source != target:
        collector.append((target, source) if undo else (source, target))
    if _path_shape(source) == _path_shape(target):
        if not retires:
            raise ValueError("A copied receipt cannot have the same source and target.")
        return ((source if undo else target, "modified"),)
    if undo:
        return ((target, "deleted"), (source, "created")) if retires else ((target, "deleted"),)
    return ((source, "deleted"), (target, "created")) if retires else ((target, "created"),)


def _distinct(changes: Sequence[MediaChange]) -> tuple[MediaChange, ...]:
    unique = tuple(dict.fromkeys(changes))
    if len({_path_shape(path) for path, _ in unique}) != len(unique):
        return ()
    return unique


@dataclass(frozen=True, slots=True)
class ScanReceipt:
    """One past change, including those later superseded by a verified Undo."""

    operation_id: str
    changes: tuple[MediaChange, ...]
    moves: tuple[MediaMove, ...]
    restored: tuple[str, ...]
    identity_paths: tuple[str, ...]
    unverified: bool = False


def _conflicting_identities(session: Session, events: Sequence[ScanEvent]) -> set[str]:
    # Same uniqueness as _exact_journal, in batches below SQLite's parameter limit.
    expected = {item.operation_id: item.journal for item in events}
    conflicts = {
        item.operation_id
        for item in events
        if _OPERATION_ID.fullmatch(item.operation_id) is None
        or expected[item.operation_id] != item.journal
    }
    for batch in batched(expected, 400):
        for name, key in _JOURNAL_KEYS.items():
            source = sql_table(name, column(key))
            ids = session.scalars(select(source.c[key]).where(source.c[key].in_(batch)).distinct())
            conflicts.update(op for op in ids if expected[op] != name)
    return conflicts


_RECEIPT_ERRORS = (
    ArtworkMutationError,
    AttributeError,
    CompanionFileError,
    FilenameRenameError,
    IndexError,
    KeyError,
    MetadataMutationError,
    RecursionError,
    TypeError,
    ValueError,
)


def _unchecked_paths(session: Session, reader: SessionFactory, event: ScanEvent) -> tuple[str, ...]:
    """Only reread hints. Never infer a change, a move or write authority from these."""
    name, op = event.journal, event.operation_id
    possible: list[object] = []
    try:
        if name == "file_transaction_events":
            for file in FileTransactionEventStore(reader).load_transaction(op):
                possible.extend((file.payload.get("source"), file.payload.get("target")))
        elif name == "filename_rename_events":
            plan = FilenameRenameEventStore(reader).load_transaction(op)[0].payload
            for member in json.loads(str(plan["plan_document"]))["members"]:
                possible.extend((member.get("target_path"), member.get("source", {}).get("path")))
        elif name == "album_move_events":
            # A conflicting or damaged plan cannot name selective scan targets.
            return ()
        elif name == "artwork_transaction_events":
            for cover in ArtworkTransactionEventStore(reader).list_events(op):
                possible.append(cover.payload.get("source_path"))
        elif name in {"artist_image_events", "playlist_file_events"}:
            store = (
                artist_image_store(reader)
                if name == "artist_image_events"
                else PlaylistFileTransactions(reader).store
            )
            possible.append(json.loads(store.transaction(op)[0].plan_document).get("target"))
        elif name == "album_cover_file_events":
            from beatneat.application.album_cover_plan import AlbumCoverPlan
            from beatneat.application.album_cover_transactions import album_cover_store

            preview = album_cover_store(reader).transaction(op)[0]
            album = AlbumCoverPlan.deserialize(preview.plan_document)
            if album.target_key == preview.target_key:
                possible.append(_media_path(str(album.target), (str(album.backup_root),)))
        elif name == "reviewed_sidecar_settlement_events":
            from beatneat.application.sidecar_settlements import SidecarSettlements

            runner = SidecarSettlements(reader)
            parent = runner.parent_plan(runner.store.transaction(op)[0])
            possible.append(_media_path(str(parent.target), (str(parent.backup_root),)))
        elif name == "duplicate_recovery_events":
            for removal in DuplicateRecoveryEventStore(reader).load_operation(op):
                possible.append(removal.payload.get("source_path"))
        elif name == "audio_repair_receipts":
            trim = AudioRepairRepository(session).get(op)
            if trim is not None:
                possible.append(str(trim.path))
        elif name == "lossless_conversion_events":
            for lossless in LosslessConversionEventStore(reader).events(op):
                possible.extend((lossless.source_path, lossless.details.get("target_path")))
        else:
            spec = _REPAIR_SPECS.get(name, FORMAT_CONVERSION_SPEC)
            for item in RepairJournal(reader, spec).events(op):
                possible.extend((item.scope, item.details.get("target")))
    except _RECEIPT_ERRORS:
        pass
    paths: dict[str, None] = {}
    for path in possible:
        try:
            paths[_media_path(path)] = None
        except ValueError:
            continue
    return tuple(paths)


def _rollback_change(reader: SessionFactory, event: ScanEvent) -> tuple[MediaChange, ...] | None:
    """A watcher could have read the promoted file before the original was put back."""
    events: Sequence[FileTransactionEvent | ArtworkTransactionEvent]
    if event.journal == "file_transaction_events":
        events = FileTransactionEventStore(reader).load_transaction(event.operation_id)
        key = "target" if event.transaction_kind == "file_undo" else "source"
    else:
        events = ArtworkTransactionEventStore(reader).list_events(event.operation_id)
        key = "source_path"
    if not any(row.event_type == "PROMOTION_INTENT" for row in events):
        return None
    path = _media_path(events[0].payload.get(key))
    if events[-1].sequence != event.sequence or events[-1].payload.get(key) != path:
        return ()
    return ((path, "modified"),)


def _scan_changes(
    session: Session, reader: SessionFactory, event: ScanEvent
) -> tuple[MediaChange, ...] | None:
    """A non-media event returns None. Empty evidence only counts as a reread hint."""
    name, op, through = event.journal, event.operation_id, event.sequence
    if event.event_type in _ROLLED_BACK:
        return _rollback_change(reader, event)
    if name == "file_transaction_events":
        return _file_changes(session, reader, op, history=True)
    if name == "filename_rename_events":
        return _filename_changes(session, reader, op, history=True)
    if name == "album_move_events":
        return _album_changes(reader, op, through=through)
    if name == "artwork_transaction_events":
        return _artwork_changes(session, reader, op, history=True)
    if name == "artist_image_events":
        # A remote upload or another program's image does not belong to this scan.
        return _navidrome_artist_changes(reader, op, through=through) or None
    if name in {"album_cover_file_events", "reviewed_sidecar_settlement_events"}:
        return _scan_sidecar_changes(reader, event)
    if name == "playlist_file_events":
        return _navidrome_playlist_changes(reader, op, through=through)
    if name == "lossless_conversion_events":
        return _lossless_changes(reader, op, through=through)
    if name == FORMAT_CONVERSION_SPEC.table:
        return _format_changes(session, reader, op, through=through)
    if name == "audio_repair_receipts":
        return _truncated_frame_changes(session, op)
    if name == "duplicate_recovery_events":
        return _duplicate_recovery_changes(session, reader, op, history=True)
    if name in _REPAIR_SPECS:
        changes = _repair_changes(session, reader, _REPAIR_SPECS[name], op, through=through)
        if (
            changes
            and name == MP2_CONTAINER_SPEC.table
            and _event_details(session, MP2_CONTAINER_SPEC, op, "RENAMED")
        ):
            # This wrapper's only change is already counted by the filename journal.
            return None
        return changes
    return ()


def verify_scan_receipts(session: Session, events: Sequence[ScanEvent]) -> tuple[ScanReceipt, ...]:
    """No new authority. Validate the direction and evidence at each terminal event."""
    if active_rehearsal() is not None:
        raise ValueError("Rehearsal receipts cannot request a scan.")
    conflicts = _conflicting_identities(session, events)
    reader = sessionmaker(bind=session.connection(), join_transaction_mode="rollback_only")
    result: list[ScanReceipt] = []
    for event in events:
        fields: dict[str, frozenset[str]] = {}
        moves: list[MediaMove] = []
        field_token = _FIELDS.set(fields)
        move_token = _MOVES.set(moves)
        try:
            changes = (
                () if event.operation_id in conflicts else _scan_changes(session, reader, event)
            )
        except _RECEIPT_ERRORS:
            changes = ()
        finally:
            _MOVES.reset(move_token)
            _FIELDS.reset(field_token)
        if changes is None:
            continue
        if not changes:
            hints = _unchecked_paths(session, reader, event)
            result.append(ScanReceipt(event.operation_id, (), (), hints, hints, unverified=True))
            continue
        written = tuple(path for path, kind in changes if kind != "deleted")
        # Missing field evidence cannot rule out an identity change. MusicBrainz
        # release-track identifiers are among the fields reported as 'other'.
        identity: tuple[str, ...] = ()
        if event.journal == "file_transaction_events":
            identity = tuple(
                path
                for path in written
                if path not in fields
                or fields[path].intersection({"title", "album", "album_artist", "other"})
            )
        restores = (
            event.transaction_kind in {"file_undo", "artwork_undo", "duplicate_restore"}
            or event.event_type in _ROLLED_BACK
            or event.event_type == "UNDONE"
        )
        reread = written if restores else ()
        if event.journal == "album_move_events":
            # A whole scan first, then a proved full reread of both mapped
            # folders, including the one the album left, also on Undo.
            reread = tuple(path for path, _ in changes)
        result.append(ScanReceipt(event.operation_id, changes, tuple(moves), reread, identity))
    return tuple(result)
