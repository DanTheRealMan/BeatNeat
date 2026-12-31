"""Read-only check-up sources beyond the incremental range counters."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, case, func, select, text
from sqlalchemy.orm import Session

from beatneat.application.cover_facts import FACTS_TABLE, library_scope
from beatneat.application.plex_activity import last_update
from beatneat.application.repair_candidates import flagged_repairs
from beatneat.db.audit_currency_sql import current_audit_expression
from beatneat.db.decode_verify_repository import never_checked, without_result
from beatneat.db.decode_verify_repository import summary_in as decode_summary
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord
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
# 0.9.10: Repair files counts the damage of the four repairs it took in. A check asked for by
# one of their names still answers, and is in no sum of all checks.
RETIRED_AUDIT_TOOLS = ("final_frames", "duration_header", "flac_rebuild")
PROJECTED_AUDIT_TOOLS = (
    "research",
    "lossless",
    "cover_only",
    "decode_verify",
    "plex_sync",
    "content_mismatch",
    "repair_files",
)


def read_projected_audit(
    factory: SessionFactory,
    key: str,
    settings: UserSettings | None,
    counts: Mapping[str, int],
) -> ToolAuditRecord | None:
    """Read projections only. Lack of evidence leaves a check without a count. ``counts``: the
    numbers of the whole Library that the check-up reads once (``unchecked_files``)."""

    now = datetime.now(UTC)
    if key == "cover_only":
        return _small_covers(factory, settings, now)
    if key == "plex_sync":
        return _last_plex_sync(factory)
    if key == "research":
        if counts["tracks"] <= counts["identified_never"] + counts["identified_unread"]:
            return None
        return ToolAuditRecord(
            now, counts["unresolved"], "Tracks that saved identification left unresolved."
        )
    record = InventoryRecordModel
    with factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        scope = library_scope(session)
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
            return read_decode_audit(session)
        if key == "repair_files" or key in RETIRED_AUDIT_TOOLS:
            # Repair files also takes what the scan could not read.
            return _structure_audit(session, key, library_files(session), now)
        if key in _STRUCTURE_TOOLS:
            return _structure_audit(session, key, scope, now)
    return None


def read_decode_audit(session: Session) -> ToolAuditRecord | None:
    """What the saved results of Full decode check say about the Library now."""

    # 0.8.64: a file nothing was measured of has no result.
    newest = session.scalar(
        text("SELECT max(verified_at) FROM decode_verifications WHERE status <> :none"),
        {"none": NO_RESULT},
    )
    if newest is None:
        return None
    result = decode_summary(session)
    verified, changed = int(result["current_results"]), int(result["changed_since_verified"])
    if not verified:
        words = "No saved full-decode result matches a current file."
    else:
        words = f"Full decode recorded damage among {verified:,} current results."
        if changed:
            words += f" {changed:,} files changed since verification."
    # 0.9.9: no all-clear while files of the Library have no result, as the tool's page says.
    never = never_checked(result)
    return ToolAuditRecord(
        _stamp(newest),
        int(result["damaged"]) if verified else 0,
        words,
        unread=max(0, without_result(result) - never),
        never=never,
    )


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
    if key == "repair_files":
        return ToolAuditRecord(
            now,
            flagged_repairs(session),
            "Files whose saved integrity finding names damage that a repair can fix.",
        )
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
            # Most findings are about something else: the text alone says so.
            func.instr(func.coalesce(findings, ""), code) > 0,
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
    """An update that failed is a finding. Any other end is no check of the Library (0.9.9): the
    update speaks for its own tracks, and the Tools list says when it was."""

    event = last_update(factory)
    if event is None or event.event_type != "FAILED":
        return None
    return ToolAuditRecord(event.occurred_at, 1, "The last saved Plex sync needs attention.")
