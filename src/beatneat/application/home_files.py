"""File counts for Home. Activity and the send previews retain their complete journals."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.media_server_health import MediaServerHealth
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import library_files
from beatneat.db.media_server_follow_up import MediaServerFollowUpJournal
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    BulkFileTransactionEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    InventoryRecordModel,
)
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.recent_file_changes import active_verified_writes


def written_songs(factory: sessionmaker[Session], days: int) -> int:
    """Count surviving destinations once, including a song written by several tools."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    with factory() as session:
        # Keep the journal heads, their proofs and the scanned files in one snapshot.
        connection = session.connection()
        driver = connection.connection.driver_connection
        if driver is not None and not driver.in_transaction:
            connection.exec_driver_sql("BEGIN")
        writes = active_verified_writes(session, cutoff)
        keys = list(writes)
        scope = library_files(session)
        song = InventoryRecordModel
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        microsecond = timedelta(microseconds=1)
        return sum(
            1
            for start in range(0, len(keys), 500)
            for path, observed in session.execute(
                select(song.normalized_path, song.outside_change_observed_at_ns).where(
                    song.normalized_path.in_(keys[start : start + 500]), *scope
                )
            )
            if observed is None or (writes[path] - epoch) // microsecond > observed // 1_000
        )


def _paired_receipts(session: Session, receipts: set[str]) -> set[str]:
    """A successful Undo cancels only a write still waiting for this same device."""
    paired: set[str] = set()
    ids = list(receipts)
    for model, undo in (
        (FileTransactionEventModel, "file_undo"),
        (BulkFileTransactionEventModel, "bulk_file_undo"),
        (ArtworkTransactionEventModel, "artwork_undo"),
        (FilenameRenameEventModel, "filename_undo"),
    ):
        for start in range(0, len(ids), 500):
            for op, parent in session.execute(
                select(model.operation_id, model.parent_operation_id).where(
                    model.operation_id.in_(ids[start : start + 500]),
                    model.transaction_kind == undo,
                    model.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
                )
            ):
                if parent and parent in receipts:
                    paired.update((op, parent))
    return paired


def _waiting_files(session: Session, entries: Sequence[JournalEntry]) -> set[str]:
    # Stopped or partly sent work still needs attention even if the local file is back.
    untouched = {
        receipt
        for entry in entries
        if entry.state in {"STARTED", "PREVIEWED"}
        for receipt in entry.started.get("receipts", ())
    }
    paired = _paired_receipts(session, untouched)
    files: set[str] = set()
    for entry in entries:
        changes = entry.started.get("changes") or ()
        receipts = entry.started.get("receipts") or ()
        if entry.state in {"STARTED", "PREVIEWED"} and receipts:
            if paired.issuperset(receipts):
                continue
            # Both queues store distinct receipt IDs in first-change order. When
            # every receipt has one row, a partial Undo can be matched exactly.
            # Keep ambiguous multi-file batches visible for the send preview.
            if len(receipts) == len(changes):
                changes = [
                    change
                    for receipt, change in zip(receipts, changes, strict=True)
                    if receipt not in paired
                ]
        for change in changes:
            if path := change.get("path"):
                files.add(str(path).casefold())
    return files


def current_waiting(
    factory: sessionmaker[Session], settings: UserSettings, saved: tuple[MediaServerHealth, ...]
) -> tuple[MediaServerHealth, ...]:
    """Replace cached event totals without contacting a player or changing its queue."""
    from beatneat.application.jriver_follow_up import JRiverSettings
    from beatneat.application.kodi_follow_up import kodi_devices

    if not any(row.label in {"Kodi", "JRiver"} for row in saved):
        return saved
    scopes = {
        "Kodi": [view.scope for view in kodi_devices(settings) if view.connection.url],
        "JRiver": [JRiverSettings.of(settings).scope] if settings.media_server_jriver.url else [],
    }
    entries = MediaServerFollowUpJournal(factory).open_entries()
    result = []
    with factory() as session:
        for row in saved:
            if row.label in scopes and row.state in {"clear", "waiting", "ok", "unknown"}:
                files: set[str] = set()
                for scope in scopes[row.label]:
                    work = [entry for entry in entries if entry.scope == scope]
                    if work:
                        files.update(_waiting_files(session, work))
                if files:
                    row = replace(row, state="waiting", waiting=len(files))
                elif row.state == "waiting":
                    # A local cancellation says nothing about the player's current library.
                    row = replace(row, state="unknown", waiting=0, detail="no_local_changes")
            result.append(row)
    return tuple(result)
