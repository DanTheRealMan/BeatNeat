"""Read-only check-up sources beyond the incremental range counters."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, case, func, select, text
from sqlalchemy.orm import Session

from beatneat.application.cover_facts import FACTS_TABLE, library_scope
from beatneat.db.audit_currency_sql import current_audit_expression
from beatneat.db.decode_verify_repository import summary_in as decode_summary
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.decode_verify import NO_RESULT

if TYPE_CHECKING:
    from beatneat.config import UserSettings

STORED_AUDIT_TOOLS = (
    "artist_names",
    "release_ids",
    "credits",
    "comment_frames",
    "folder_art",
    "backup_compare",
    "plex_artists",
    "album_duplicates",
    "plex_sidecars",
    "media_servers",
)

_STRUCTURE_TOOLS = {
    "content_mismatch": (
        "extension_content_mismatch",
        "Files whose saved integrity finding says the extension and audio differ.",
    ),
    "final_frames": (
        "truncated_final_frame",
        "MP3 files whose saved integrity finding shows a cut-short final frame.",
    ),
    "duration_header": (
        "duration_header_wrong",
        "MP3 files whose saved integrity finding shows a wrong duration header.",
    ),
    "flac_rebuild": (
        "flac_structure_invalid",
        "FLAC files with a saved structural finding. Review checks whether they are repairable.",
    ),
}
PROJECTED_AUDIT_TOOLS = (
    "research",
    "lossless",
    "cover_only",
    "decode_verify",
    "plex_sync",
    *_STRUCTURE_TOOLS,
)


def read_projected_audit(
    factory: SessionFactory, key: str, settings: UserSettings | None
) -> ToolAuditRecord | None:
    """Read projections only. Lack of evidence leaves a check without a count."""

    now = datetime.now(UTC)
    if key == "cover_only":
        return _small_covers(factory, settings, now)
    if key == "plex_sync":
        return _last_plex_sync(factory)
    record = InventoryRecordModel
    with factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        scope = library_scope(session)
        if key == "research":
            settled = record.identification_state.in_(("identified", "ambiguous", "unresolved"))
            if session.scalar(select(record.id).where(*scope, settled).limit(1)) is None:
                return None
            found = session.scalar(
                select(func.count())
                .select_from(record)
                .where(*scope, record.identification_state == "unresolved")
            )
            return ToolAuditRecord(
                now, int(found or 0), "Tracks that saved identification left unresolved."
            )
        if key == "lossless":
            if session.scalar(select(record.id).where(*scope).limit(1)) is None:
                return None
            filename = func.lower(record.filename)
            found = session.scalar(
                select(func.count())
                .select_from(record)
                .where(
                    *scope,
                    filename.like("%.wav") | filename.like("%.wave") | filename.like("%.shn"),
                )
            )
            return ToolAuditRecord(
                now,
                int(found or 0),
                "Scanned WAV and Shorten filenames. Review verifies the formats.",
            )
        if key == "decode_verify":
            # 0.8.64: a file nothing was measured of has no result.
            newest = session.scalar(
                text("SELECT max(verified_at) FROM decode_verifications WHERE status <> :none"),
                {"none": NO_RESULT},
            )
            if newest is None:
                return None
            result = decode_summary(session)
            verified = int(result["current_results"])
            if not verified:
                return ToolAuditRecord(
                    _stamp(newest), 0, "No saved full-decode result matches a current file."
                )
            if result["changed_since_verified"]:
                return ToolAuditRecord(
                    _stamp(newest),
                    int(result["damaged"]),
                    f"Full decode recorded damage among {verified:,} current results. "
                    f"{int(result['changed_since_verified']):,} files changed since verification.",
                )
            return ToolAuditRecord(
                now,
                int(result["damaged"]),
                f"Full decode recorded damage among {verified:,} current results.",
            )
        if key in _STRUCTURE_TOOLS:
            return _structure_audit(session, key, scope, now)
    return None


def _structure_audit(
    session: Session, key: str, scope: Sequence[ColumnElement[bool]], now: datetime
) -> ToolAuditRecord | None:
    record = InventoryRecordModel
    if (
        session.scalar(
            select(record.id).where(*scope, record.audio_integrity_state != "not_checked").limit(1)
        )
        is None
    ):
        return None
    code, words = _STRUCTURE_TOOLS[key]
    findings = record.audio_integrity_findings
    safe_json = case((func.json_valid(findings), findings), else_="[]")
    details = func.json_each(safe_json).table_valued("value")
    has_code = (
        select(1)
        .select_from(details)
        .where(func.json_extract(details.c.value, "$.code") == code)
        .exists()
    )
    found = session.scalar(
        select(func.count())
        .select_from(record)
        .where(
            *scope,
            record.audio_integrity_state.in_(("fail", "attention")),
            # 0.8.63: only verdicts today's audit stands behind.
            current_audit_expression(),
            has_code,
        )
    )
    return ToolAuditRecord(now, int(found or 0), words)


def _small_covers(
    factory: SessionFactory, settings: UserSettings | None, now: datetime
) -> ToolAuditRecord | None:
    from beatneat.application.album_index import (
        ALBUM_CACHE,
        AlbumRules,
        read_album_facts,
        read_album_index,
    )

    with factory() as session:
        if session.scalar(select(FACTS_TABLE.c.inventory_record_id).limit(1)) is None:
            return None
    index = read_album_index(factory)
    facts = read_album_facts(factory, index)
    if not facts.facts_available:
        return None
    rules = AlbumRules.from_settings(settings)
    found = ALBUM_CACHE.selection(index, facts, rules).counts()["small_cover"]
    return ToolAuditRecord(
        now, found, f"Albums whose saved cover is under {rules.small_cover_min_pixels:,} pixels."
    )


def _stamp(raw: str) -> datetime:
    moment = datetime.fromisoformat(raw)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _last_plex_sync(factory: SessionFactory) -> ToolAuditRecord | None:
    for event in WorkflowActivityEventStore(factory).list_recent(limit=200):
        if event.operation_kind != "plex_sync":
            continue
        if event.event_type == "COMPLETED":
            return ToolAuditRecord(event.occurred_at, 0, "The last saved Plex sync completed.")
        if event.event_type in {"FAILED", "BLOCKED"}:
            return ToolAuditRecord(
                event.occurred_at, 1, "The last saved Plex sync needs attention."
            )
    return None
