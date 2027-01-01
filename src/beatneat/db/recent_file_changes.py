"""Read the journal evidence shared by Library and Recently fixed playlists."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from sqlalchemy import exists, func, literal, or_, select, text
from sqlalchemy.orm import aliased, sessionmaker

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    ArtworkTransactionEventModel,
    FilenameRenameEventModel,
    FileTransactionEventModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    PendingFileRecoveryModel,
    ReviewDecisionModel,
)
from beatneat.db.proposal_continuity import current_candidate
from beatneat.db.rehearsal import active_rehearsal
from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


type FormatExportProofs = dict[tuple[str, int], list[tuple[int | None, str]]]


# A write takes seconds for a step, a long song on a slow share takes minutes. One that has stood
# still for longer does not run any more.
_STILL_RUNNING: Final = timedelta(hours=1)
_WRITTEN_STEPS: Final = frozenset(
    {
        "PROMOTION_INTENT",
        "TARGET_PROMOTED",
        "SOURCE_REMOVAL_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
    }
)


def pending_write_proofs(session: Session, *, refused: Collection[str] = ()) -> FormatExportProofs:
    """The songs that a running write has just put in place: by path and size, the digest.

    Only open promotion heads, never old receipts for the same path. A write that waits for its
    drive, that stands still or that the scan could not finish (``refused``) protects nothing.
    Its song is read like any other, so no entry keeps a song out of the Library."""
    pending = PendingFileRecoveryModel
    rows = session.execute(
        select(pending.family, pending.operation_id, pending.event_sequence, pending.volume).where(
            pending.family.in_(("file", "artwork"))
        )
    ).all()
    waiting = {(row.family, row.operation_id) for row in rows if row.volume}
    now = datetime.now(UTC)
    proofs: FormatExportProofs = {}
    for family, model in (
        ("file", FileTransactionEventModel),
        ("artwork", ArtworkTransactionEventModel),
    ):
        heads = [
            row.event_sequence
            for row in rows
            if row.family == family
            and (family, row.operation_id) not in waiting
            and row.operation_id not in refused
        ]
        found = (
            row
            for some in batched(heads, 500)
            for row in session.scalars(select(model).where(model.sequence.in_(some)))
        )
        for row in found:
            head = cast("FileTransactionEventModel | ArtworkTransactionEventModel", row)
            at = head.occurred_at
            since = now - (at if at.tzinfo else at.replace(tzinfo=UTC))
            if head.event_type not in _WRITTEN_STEPS or abs(since) > _STILL_RUNNING:
                continue
            try:
                payload = json.loads(head.payload_document)
                after = payload["after"]
                path = payload[
                    {"file_apply": "target", "file_undo": "source"}.get(
                        head.transaction_kind, "source_path"
                    )
                ]
                size = after["size_bytes"]
                digest = after["sha256_hex" if family == "file" else "sha256"]
                if isinstance(path, str) and type(size) is int and isinstance(digest, str):
                    proofs.setdefault((normalize_path(Path(path)), size), []).append((None, digest))
            except Exception:
                logging.getLogger(__name__).exception("Could not read a pending write during scan.")
    return proofs


def format_export_journal_tip(session: Session) -> int | None:
    """One append-only revision for the scan's in-memory export proof cache."""
    tip = session.execute(text("SELECT max(sequence) FROM format_conversion_events")).scalar_one()
    return int(tip) if tip is not None else None


def format_export_proofs(session: Session) -> FormatExportProofs:
    """Staged and committed byte proofs for exports that have no completed Undo."""
    rows = session.execute(
        text("""
            SELECT json_extract(initial.payload_document, '$.details.target') AS target,
                   json_extract(published.payload_document, '$.details.size') AS size,
                   json_extract(published.payload_document, '$.details.modified_time_ns')
                     AS modified,
                   json_extract(published.payload_document, '$.details.sha256') AS sha256
            FROM format_conversion_events AS published
            JOIN format_conversion_events AS initial
              ON initial.conversion_id = published.conversion_id AND initial.event_index = 1
            JOIN format_conversion_events AS staged
              ON staged.conversion_id = published.conversion_id AND staged.event_type = 'STAGED'
            WHERE published.event_type = 'COMMITTED'
              AND json_type(initial.payload_document, '$.details.enter_library') = 'false'
              AND json_type(initial.payload_document, '$.details.retire_source') = 'false'
              AND json_extract(staged.payload_document, '$.details')
                    = json_extract(published.payload_document, '$.details')
              AND NOT EXISTS (
                SELECT 1 FROM format_conversion_events AS undone
                WHERE undone.conversion_id = published.conversion_id
                  AND undone.event_type = 'UNDONE'
              )
        """)
    )
    proofs: FormatExportProofs = {}
    for target, size, modified, digest in rows:
        if (
            not isinstance(target, str)
            or type(size) is not int
            or size <= 0
            or not isinstance(digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or (modified is not None and (type(modified) is not int or modified < 0))
        ):
            continue
        path = Path(target)
        if path.is_absolute() and ".." not in path.parts:
            proofs.setdefault((normalize_path(path), size), []).append((modified, digest))
    return proofs


def recent_verified_paths(
    session: Session, cutoff: datetime, *, active_only: bool = False
) -> set[str]:
    """Playlists retain the verified change history."""
    return set(_read_recent_verified_changes(session, cutoff, active_only=active_only))


def active_verified_writes(session: Session, cutoff: datetime) -> dict[str, datetime]:
    """Home needs the latest surviving write time to compare with the scan."""
    return _read_recent_verified_changes(session, cutoff, active_only=True)


def recent_verified_changes(
    session: Session, cutoff: datetime, *, include_restores: bool = False
) -> dict[str, datetime]:
    """Latest verified change time for each current destination in the window."""
    cutoff = _utc_cutoff(cutoff)
    candidates = _change_candidates(session, cutoff, include_restores=include_restores)
    return {path: time for path, time in candidates.items() if time >= cutoff}


def recent_verified_change_for_path(
    session: Session, normalized_path: str, cutoff: datetime
) -> datetime | None:
    """Find one current destination in the same verified journal window as Library."""
    cutoff = _utc_cutoff(cutoff)
    candidates = _change_candidates(session, cutoff, include_restores=True)
    occurred = candidates.get(normalized_path)
    return occurred if occurred is not None and occurred >= cutoff else None


def _utc_cutoff(cutoff: datetime) -> datetime:
    return cutoff.replace(tzinfo=UTC) if cutoff.tzinfo is None else cutoff.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class _ChangeCache:
    key: tuple[int, int, datetime, bool]
    changes: dict[str, datetime]


def _change_candidates(
    session: Session, cutoff: datetime, *, include_restores: bool
) -> dict[str, datetime]:
    connection = session.connection()
    driver = connection.connection.driver_connection
    if (
        driver is None
        or driver.in_transaction
        or session.new
        or session.dirty
        or session.deleted
        or active_rehearsal() is not None
    ):
        return _read_recent_verified_changes(session, cutoff, include_restores=include_restores)

    # data_version is comparable only on one physical connection. total_changes also
    # invalidates our entry when that same connection was checked out by a writer.
    # A write during the read leaves the result under the old key and forces a fresh read.
    version = connection.exec_driver_sql("PRAGMA data_version").scalar_one()
    earliest = cutoff.replace(minute=0, second=0, microsecond=0)
    key = (int(version), int(driver.total_changes), earliest, include_restores)
    slot = "mp3_cleaner_recent_file_changes"
    cached = connection.info.get(slot)
    if isinstance(cached, _ChangeCache) and cached.key == key:
        return cached.changes
    changes = _read_recent_verified_changes(session, earliest, include_restores=include_restores)
    connection.info[slot] = _ChangeCache(key, changes)
    return changes


def _read_recent_verified_changes(
    session: Session, cutoff: datetime, *, include_restores: bool = False, active_only: bool = False
) -> dict[str, datetime]:
    from beatneat.db.media_server_receipts import active_format_changes, media_changes_for_operation

    found: dict[str, datetime] = {}
    for model, journal, field in (
        (FileTransactionEventModel, "file", "$.target"),
        (ArtworkTransactionEventModel, "artwork", "$.source_path"),
    ):
        for path, occurred in _recent_applies(session, model, journal, field, cutoff, active_only):
            _record_latest(found, path, occurred)
    if active_only:
        for path, occurred in active_format_changes(session, cutoff):
            _record_latest(found, path, occurred)
    # Let the existing journal readers verify destination paths and successful terminal states
    # for multi-file renames, conversions and repairs, including each operation's Undo.
    rename = FilenameRenameEventModel
    renames = session.execute(
        select(rename.operation_id, rename.occurred_at).where(
            rename.occurred_at >= cutoff,
            rename.transaction_kind == "filename_apply",
            rename.event_type == "COMMITTED",
        )
    ).all()
    # These journals append Undo under the original ID. Their server receipts describe
    # the restored source as changed. Exclude the operation before combining paths so a
    # different write still in place on the same song survives.
    conversions_and_repairs = session.execute(
        text("""
            SELECT operation_id, occurred_at FROM lossless_conversion_events
            WHERE event_type = 'COMPLETED' AND julianday(occurred_at) >= julianday(:cutoff)
              AND (:active_only = 0 OR NOT EXISTS (
                  SELECT 1 FROM lossless_conversion_events AS undone
                  WHERE undone.operation_id = lossless_conversion_events.operation_id
                    AND undone.event_type = 'UNDONE'
              ))
            UNION
            SELECT conversion_id, occurred_at FROM format_conversion_events
            WHERE :active_only = 0 AND event_type = 'COMMITTED'
              AND julianday(occurred_at) >= julianday(:cutoff)
            UNION
            SELECT conversion_id, occurred_at FROM mp2_container_events
            WHERE event_type = 'CONVERTED' AND julianday(occurred_at) >= julianday(:cutoff)
              AND (:active_only = 0 OR NOT EXISTS (
                  SELECT 1 FROM mp2_container_events AS undone
                  WHERE undone.conversion_id = mp2_container_events.conversion_id
                    AND undone.event_type = 'UNDONE'
              ))
            UNION
            SELECT repair_id, occurred_at FROM riff_mp3_repair_events
            WHERE event_type = 'REPAIRED' AND julianday(occurred_at) >= julianday(:cutoff)
              AND (:active_only = 0 OR NOT EXISTS (
                  SELECT 1 FROM riff_mp3_repair_events AS undone
                  WHERE undone.repair_id = riff_mp3_repair_events.repair_id
                    AND undone.event_type = 'UNDONE'
              ))
            UNION
            SELECT repair_id, occurred_at FROM audio_repair_events
            WHERE event_type = 'REPAIRED' AND julianday(occurred_at) >= julianday(:cutoff)
              AND (:active_only = 0 OR NOT EXISTS (
                  SELECT 1 FROM audio_repair_events AS undone
                  WHERE undone.repair_id = audio_repair_events.repair_id
                    AND undone.event_type = 'UNDONE'
              ))
            UNION
            SELECT operation_id, created_at FROM audio_repair_receipts
            WHERE undone_at IS NULL AND state = 'done'
              AND julianday(created_at) >= julianday(:cutoff)
        """),
        {"cutoff": cutoff.isoformat(), "active_only": active_only},
    ).all()
    reader = sessionmaker(bind=session.get_bind())
    restores: tuple[tuple[str, datetime | str], ...] = ()
    if include_restores:
        restores = tuple(
            session.execute(
                text("""
                SELECT operation_id, occurred_at FROM file_transaction_events
                WHERE transaction_kind = 'file_undo'
                  AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                  AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT operation_id, occurred_at FROM filename_rename_events
                WHERE transaction_kind = 'filename_undo'
                  AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                  AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT operation_id, occurred_at FROM artwork_transaction_events
                WHERE transaction_kind = 'artwork_undo'
                  AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                  AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT operation_id, occurred_at FROM bulk_file_transaction_events
                WHERE transaction_kind = 'bulk_file_undo'
                  AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
                  AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT operation_id, occurred_at FROM duplicate_recovery_events
                WHERE transaction_kind = 'duplicate_restore' AND event_type = 'COMPLETED'
                  AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT operation_id, undone_at FROM audio_repair_receipts
                WHERE undone_at IS NOT NULL AND state = 'done'
                  AND julianday(undone_at) >= julianday(:cutoff)
                UNION
                SELECT operation_id, occurred_at FROM lossless_conversion_events
                WHERE event_type = 'UNDONE' AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT conversion_id, occurred_at FROM format_conversion_events
                WHERE event_type = 'UNDONE' AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT conversion_id, occurred_at FROM mp2_container_events
                WHERE event_type = 'UNDONE' AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT repair_id, occurred_at FROM riff_mp3_repair_events
                WHERE event_type = 'UNDONE' AND julianday(occurred_at) >= julianday(:cutoff)
                UNION
                SELECT repair_id, occurred_at FROM audio_repair_events
                WHERE event_type = 'UNDONE' AND julianday(occurred_at) >= julianday(:cutoff)
            """),
                {"cutoff": cutoff.isoformat()},
            )
        )
    for operation, occurred in (*renames, *conversions_and_repairs, *restores):
        for path, action in media_changes_for_operation(reader, operation):
            if action in {"created", "modified"}:
                _record_latest(found, path, occurred)
    return found


def _record_latest(found: dict[str, datetime], path: str, value: datetime | str) -> None:
    occurred = datetime.fromisoformat(value) if isinstance(value, str) else value
    if occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    key = normalize_path(Path(path))
    previous = found.get(key)
    if previous is None or occurred > previous:
        found[key] = occurred


def _recent_applies(
    session: Session,
    model: type[FileTransactionEventModel] | type[ArtworkTransactionEventModel],
    journal: str,
    target_field: str,
    cutoff: datetime,
    active_only: bool,
) -> Iterator[tuple[str, datetime]]:
    undo = aliased(model)
    committed = ("COMMITTED", "RECOVERED_COMMITTED")
    revoked = exists(
        select(1).where(
            undo.parent_operation_id == model.operation_id,
            # Render the trusted journal kind so SQLite can use its partial Undo index.
            undo.transaction_kind == literal(f"{journal}_undo", literal_execute=True),
            undo.event_type.in_(committed),
        )
    )
    statement = (
        select(func.json_extract(model.payload_document, target_field), model.occurred_at)
        .where(
            model.occurred_at >= cutoff,
            model.transaction_kind == f"{journal}_apply",
            model.event_type.in_(committed),
            ~revoked,
        )
        .execution_options(yield_per=256)
    )
    if active_only and model is FileTransactionEventModel:
        # A Review write belongs to this recording only while its own proposal does.
        # Standalone tag tools consume no research candidate.
        decision = ReviewDecisionModel
        candidate = IdentificationCandidateModel
        statement = (
            statement.outerjoin(
                decision, decision.id == FileTransactionEventModel.manifest_decision_id
            )
            .outerjoin(
                InventoryRecordModel, InventoryRecordModel.id == decision.inventory_record_id
            )
            .outerjoin(candidate, candidate.id == decision.candidate_id)
            .where(
                or_(
                    FileTransactionEventModel.manifest_decision_id.is_(None),
                    decision.provider.in_(TRANSACTION_ONLY_PROVIDERS),
                    current_candidate(),
                )
            )
        )
    for path, occurred in session.execute(statement):
        if isinstance(path, str):
            yield path, occurred
